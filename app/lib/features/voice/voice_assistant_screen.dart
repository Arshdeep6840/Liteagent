import 'dart:async';
import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../../core/api_client.dart';
import '../../core/theme.dart';
import '../approvals/approval_card.dart';
import '../common/glass_orb.dart';
import 'mobile_wake_service.dart';
import 'voice_controller.dart';

/// Full-screen distraction-free "Hey Lite" Voice Assistant overlay.
///
/// Reuses the existing [MobileVoiceStreamController], [VoiceService],
/// [LiteAgentApiClient.streamChat], and [ApprovalCard] so voice commands share
/// the exact same agent runtime, SSE stream, session context, and HITL gates.
class VoiceAssistantScreen extends StatefulWidget {
  final LiteAgentApiClient apiClient;
  final MobileVoiceStreamController voiceController;
  final VoiceService voiceService;
  final String? initialSessionId;
  final ValueChanged<String>? onSessionChanged;
  final VoidCallback? onTurnCompleted;

  const VoiceAssistantScreen({
    super.key,
    required this.apiClient,
    required this.voiceController,
    required this.voiceService,
    this.initialSessionId,
    this.onSessionChanged,
    this.onTurnCompleted,
  });

  /// Launch the dedicated overlay with a smooth fade+scale transition.
  static Future<void> open(
    BuildContext context, {
    required LiteAgentApiClient apiClient,
    required MobileVoiceStreamController voiceController,
    required VoiceService voiceService,
    String? initialSessionId,
    ValueChanged<String>? onSessionChanged,
    VoidCallback? onTurnCompleted,
  }) {
    return Navigator.of(context).push(
      PageRouteBuilder<void>(
        opaque: true,
        transitionDuration: const Duration(milliseconds: 220),
        reverseTransitionDuration: const Duration(milliseconds: 180),
        pageBuilder: (_, __, ___) => VoiceAssistantScreen(
          apiClient: apiClient,
          voiceController: voiceController,
          voiceService: voiceService,
          initialSessionId: initialSessionId,
          onSessionChanged: onSessionChanged,
          onTurnCompleted: onTurnCompleted,
        ),
        transitionsBuilder: (_, anim, __, child) {
          final curved = CurvedAnimation(parent: anim, curve: Curves.easeOutCubic);
          return FadeTransition(
            opacity: curved,
            child: ScaleTransition(
              scale: Tween<double>(begin: 0.97, end: 1.0).animate(curved),
              child: child,
            ),
          );
        },
      ),
    );
  }

  @override
  State<VoiceAssistantScreen> createState() => _VoiceAssistantScreenState();
}

class _VoiceAssistantScreenState extends State<VoiceAssistantScreen>
    with SingleTickerProviderStateMixin {
  late final AnimationController _animCtrl;
  final TextEditingController _kbCtrl = TextEditingController();
  final FocusNode _kbFocus = FocusNode();
  final FocusNode _rootFocus = FocusNode();
  final List<(String role, String text)> _turns = [];

  StreamSubscription<SseEvent>? _chatSub;
  String? _sessionId;
  VoiceState _uiState = VoiceState.idle;
  String _transcript = '';
  String _response = '';
  String _errorMsg = '';
  Map<String, dynamic>? _pendingApproval;
  bool _continuous = false;
  bool _showHistory = false;
  bool _showKeyboard = false;
  bool _speaking = false;
  bool _disposed = false;

  static const int _waveBars = 22;

  @override
  void initState() {
    super.initState();
    _sessionId = widget.initialSessionId;
    _animCtrl = AnimationController(
      vsync: this,
      duration: const Duration(milliseconds: 2400),
    )..repeat();

    widget.voiceController.addListener(_onVoiceChanged);
    widget.voiceController.setOverlayCommandHandler(_handleVoiceCommand);

    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!_disposed &&
          !widget.voiceController.isMuted &&
          widget.voiceController.state == VoiceState.idle) {
        unawaited(_startListening());
      }
    });
  }

  void _onVoiceChanged() {
    if (_disposed || !mounted) return;
    final vc = widget.voiceController;
    if (_chatSub != null || _speaking) {
      setState(() {});
      return;
    }
    setState(() {
      _uiState = vc.state;
      if (vc.state == VoiceState.error && vc.statusMessage.isNotEmpty) {
        _errorMsg = vc.statusMessage;
      }
    });
  }

  Future<void> _startListening() async {
    if (_disposed || widget.voiceController.isMuted) return;
    if (_speaking) {
      await widget.voiceService.stopSpeaking();
      _speaking = false;
    }
    if (mounted) {
      setState(() {
        _errorMsg = '';
        _uiState = VoiceState.listening;
      });
    }
    await widget.voiceController.togglePushToTalk();
  }

  Future<void> _handleOrbTap() async {
    HapticFeedback.lightImpact();
    if (_speaking) {
      await widget.voiceService.stopSpeaking();
      _speaking = false;
      if (!widget.voiceController.isMuted) {
        await _startListening();
      } else if (mounted) {
        setState(() => _uiState = VoiceState.idle);
      }
      return;
    }
    if (_chatSub != null) {
      await _chatSub?.cancel();
      _chatSub = null;
      if (mounted) setState(() => _uiState = VoiceState.idle);
      return;
    }
    if (widget.voiceController.isListening) {
      await widget.voiceController.finishListening();
      return;
    }
    if (widget.voiceController.isMuted) {
      widget.voiceController.setMuted(false);
    }
    await _startListening();
  }

  void _handleVoiceCommand(String rawCommand) {
    final clean = rawCommand.trim();
    if (_disposed || clean.isEmpty) return;

    unawaited(_chatSub?.cancel());
    unawaited(widget.voiceService.stopSpeaking());
    _speaking = false;

    setState(() {
      _transcript = clean;
      _response = '';
      _errorMsg = '';
      _pendingApproval = null;
      _uiState = VoiceState.processing;
      _turns.add(('user', clean));
    });

    final buf = StringBuffer();
    _chatSub = widget.apiClient
        .streamChat(prompt: clean, sessionId: _sessionId)
        .listen(
      (ev) {
        if (_disposed || !mounted) return;
        if (ev.event == 'status') {
          final sid = ev.data['session_id']?.toString();
          if (sid != null && sid.isNotEmpty) {
            _sessionId = sid;
            widget.onSessionChanged?.call(sid);
          }
        } else if (ev.event == 'approval_required') {
          final tool = '${ev.data['tool_name'] ?? 'action'}'.replaceAll('_', ' ');
          setState(() => _pendingApproval = Map<String, dynamic>.from(ev.data));
          unawaited(widget.voiceService.speak('Approval needed to run $tool.'));
        } else if (ev.event == 'token') {
          buf.write('${ev.data['delta'] ?? ''}');
          setState(() => _response = buf.toString());
        } else if (ev.event == 'error') {
          setState(() {
            _errorMsg = '${ev.data['message'] ?? 'Request failed'}';
            _uiState = VoiceState.error;
          });
        }
      },
      onError: (Object err) {
        _chatSub = null;
        if (_disposed || !mounted) return;
        setState(() {
          _errorMsg = 'Could not reach LiteAgent Hub: $err';
          _uiState = VoiceState.error;
        });
      },
      onDone: () async {
        _chatSub = null;
        if (_disposed || !mounted) return;
        final finalReply = buf.toString().trim();
        if (finalReply.isNotEmpty) {
          _turns.add(('assistant', finalReply));
          widget.onTurnCompleted?.call();
          setState(() {
            _speaking = true;
            _uiState = VoiceState.speaking;
          });
          await widget.voiceService.speak(_stripMarkdownForSpeech(finalReply));
          // Approximate completion delay for native TTS fire-and-forget channels.
          final estMs = (finalReply.length * 42).clamp(1200, 12000);
          await Future<void>.delayed(Duration(milliseconds: estMs));
          if (_disposed || !mounted || !_speaking) return;
          _speaking = false;
          setState(() => _uiState = VoiceState.idle);
          if (_continuous && !widget.voiceController.isMuted) {
            await _startListening();
          }
        } else if (_uiState != VoiceState.error) {
          setState(() => _uiState = VoiceState.idle);
        }
      },
      cancelOnError: true,
    );
  }

  String _stripMarkdownForSpeech(String text) {
    return text
        .replaceAll(RegExp(r'```[\s\S]*?```'), ' Code block available in chat. ')
        .replaceAll(RegExp(r'\[([^\]]+)\]\([^)]+\)'), r'$1')
        .replaceAll(RegExp(r'[#*_`>~]'), '')
        .trim();
  }

  Future<void> _decideApproval(String decision, {String? rememberMode}) async {
    final ap = _pendingApproval;
    if (ap == null) return;
    final id = '${ap['approval_id'] ?? ''}';
    setState(() => _pendingApproval = null);
    try {
      await widget.apiClient.decideApproval(
        approvalId: id,
        decision: decision,
        rememberMode: rememberMode,
      );
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text('Approval failed: $e')),
        );
      }
    }
  }

  Future<void> _close() async {
    await _chatSub?.cancel();
    _chatSub = null;
    await widget.voiceService.stopSpeaking();
    _speaking = false;
    if (widget.voiceController.isListening) {
      await widget.voiceController.cancelListening();
    }
    if (mounted) Navigator.of(context).pop();
  }

  @override
  void dispose() {
    _disposed = true;
    widget.voiceController.setOverlayCommandHandler(null);
    widget.voiceController.removeListener(_onVoiceChanged);
    _chatSub?.cancel();
    unawaited(widget.voiceService.stopSpeaking());
    _animCtrl.dispose();
    _kbCtrl.dispose();
    _kbFocus.dispose();
    _rootFocus.dispose();
    super.dispose();
  }

  Color _stateAccent(ThemeData theme) {
    return switch (_uiState) {
      VoiceState.listening => LiteAgentTokens.danger,
      VoiceState.processing => const Color(0xFF6366F1),
      VoiceState.speaking => theme.colorScheme.primary,
      VoiceState.error => LiteAgentTokens.danger,
      VoiceState.idle => theme.colorScheme.primary,
    };
  }

  String _stateHeadline() {
    if (widget.voiceController.isMuted && _uiState == VoiceState.idle) {
      return 'Microphone muted';
    }
    return switch (_uiState) {
      VoiceState.listening => 'Listening…',
      VoiceState.processing => 'Thinking…',
      VoiceState.speaking => 'Speaking… (tap orb to interrupt)',
      VoiceState.error => 'Voice error',
      VoiceState.idle => widget.voiceController.isBackgroundActive
          ? 'Hey Lite active (even when closed)'
          : 'Tap the orb to speak',
    };
  }

  Widget _buildOrb(ThemeData theme) {
    final (primary, secondary, highlight) = switch (_uiState) {
      VoiceState.listening => (
          const Color(0xFFEF4444),
          const Color(0xFFBE123C),
          const Color(0xFFFCA5A5),
        ),
      VoiceState.processing => (
          const Color(0xFF6366F1),
          const Color(0xFF3B82F6),
          const Color(0xFFC4B5FD),
        ),
      _ => (
          const Color(0xFF2B7FFF),
          const Color(0xFF6366F1),
          const Color(0xFF7DD3FC),
        ),
    };
    return GestureDetector(
      onTap: _handleOrbTap,
      child: Semantics(
        button: true,
        label: _stateHeadline(),
        child: ListenableBuilder(
          listenable: widget.voiceController,
          builder: (_, __) => LiteAgentGlassOrb(
            size: 146,
            showRings: true,
            primaryColor: primary,
            secondaryColor: secondary,
            highlightColor: highlight,
            pulseLevel: _uiState == VoiceState.listening
                ? widget.voiceController.audioLevel
                : (_uiState == VoiceState.speaking ? 0.35 : 0.0),
          ),
        ),
      ),
    );
  }

  Widget _buildWaveform(ThemeData theme) {
    final accent = _stateAccent(theme);
    return AnimatedBuilder(
      animation: _animCtrl,
      builder: (_, __) {
        final phase = _animCtrl.value * 2 * math.pi;
        final rms = widget.voiceController.audioLevel;
        return SizedBox(
          height: 48,
          child: Row(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.center,
            children: List.generate(_waveBars, (i) {
              final norm = (i - (_waveBars - 1) / 2) / (_waveBars / 2);
              final env = math.max(0.2, 1.0 - norm * norm * 0.72);
              final height = switch (_uiState) {
                VoiceState.listening =>
                  8.0 + env * (0.18 + rms * 0.82) * (0.65 + 0.35 * math.sin(phase * 3 + i * 0.7)) * 38,
                VoiceState.speaking =>
                  8.0 + env * (0.35 + 0.65 * math.sin(phase * 2.5 + i * 0.55).abs()) * 32,
                VoiceState.processing =>
                  8.0 + env * (0.3 + 0.4 * math.sin(phase * 2 + i * 0.45).abs()) * 18,
                _ => 5.0 + env * (0.15 + 0.1 * math.sin(phase + i * 0.35)) * 10,
              };
              return Container(
                width: 4,
                height: height,
                margin: const EdgeInsets.symmetric(horizontal: 2.2),
                decoration: BoxDecoration(
                  color: accent.withValues(alpha: _uiState == VoiceState.idle ? 0.55 : 0.92),
                  borderRadius: BorderRadius.circular(999),
                ),
              );
            }),
          ),
        );
      },
    );
  }

  Widget _buildControlButton({
    required IconData icon,
    required String label,
    required VoidCallback onTap,
    bool active = false,
    bool danger = false,
  }) {
    final theme = Theme.of(context);
    final fg = danger
        ? LiteAgentTokens.danger
        : (active ? theme.colorScheme.primary : theme.colorScheme.onSurfaceVariant);
    final bg = active
        ? theme.colorScheme.primary.withValues(alpha: 0.14)
        : (danger
            ? LiteAgentTokens.danger.withValues(alpha: 0.10)
            : theme.colorScheme.surfaceContainerHighest.withValues(alpha: 0.6));
    return Material(
      color: bg,
      borderRadius: BorderRadius.circular(999),
      child: InkWell(
        borderRadius: BorderRadius.circular(999),
        onTap: onTap,
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 11),
          child: Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              Icon(icon, size: 19, color: fg),
              const SizedBox(width: 6),
              Text(
                label,
                style: TextStyle(fontSize: 13, fontWeight: FontWeight.w600, color: fg),
              ),
            ],
          ),
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final muted = widget.voiceController.isMuted;

    return CallbackShortcuts(
      bindings: {
        const SingleActivator(LogicalKeyboardKey.escape): () => unawaited(_close()),
        const SingleActivator(LogicalKeyboardKey.space): () {
          if (!_kbFocus.hasFocus) unawaited(_handleOrbTap());
        },
      },
      child: Focus(
        focusNode: _rootFocus,
        autofocus: true,
        child: Scaffold(
          backgroundColor: Colors.transparent,
          body: LiteAgentAtmosphericBackdrop(
            glowCenter: const Alignment(0, -0.22),
            accentOverride: _stateAccent(theme),
            child: SafeArea(
              child: Column(
                children: [
                  Padding(
                    padding: const EdgeInsets.fromLTRB(16, 10, 12, 4),
                    child: Row(
                      children: [
                        Container(
                          width: 34,
                          height: 34,
                          decoration: BoxDecoration(
                            color: theme.colorScheme.primary.withValues(alpha: 0.14),
                            borderRadius: BorderRadius.circular(10),
                          ),
                          child: Icon(Icons.bolt_rounded, color: theme.colorScheme.primary, size: 20),
                        ),
                        const SizedBox(width: 10),
                        const Text(
                          'Hey Lite',
                          style: TextStyle(fontSize: 17, fontWeight: FontWeight.w700),
                        ),
                        const Spacer(),
                        IconButton(
                          tooltip: 'Continuous conversation',
                          icon: Icon(
                            Icons.autorenew_rounded,
                            color: _continuous ? theme.colorScheme.primary : null,
                          ),
                          onPressed: () => setState(() => _continuous = !_continuous),
                        ),
                        IconButton(
                          tooltip: 'Conversation history',
                          icon: Icon(
                            Icons.forum_outlined,
                            color: _showHistory ? theme.colorScheme.primary : null,
                          ),
                          onPressed: () => setState(() => _showHistory = !_showHistory),
                        ),
                        IconButton(
                          tooltip: 'Close (Esc)',
                          icon: const Icon(Icons.close_rounded),
                          onPressed: () => unawaited(_close()),
                        ),
                      ],
                    ),
                  ),
                  Expanded(
                    child: _showHistory
                        ? _turns.isEmpty
                            ? const Center(child: Text('No voice turns yet.'))
                            : ListView.builder(
                                padding: const EdgeInsets.all(16),
                                itemCount: _turns.length,
                                itemBuilder: (_, i) {
                                  final (role, text) = _turns[i];
                                  final isUser = role == 'user';
                                  return Align(
                                    alignment: isUser ? Alignment.centerRight : Alignment.centerLeft,
                                    child: Container(
                                      margin: const EdgeInsets.only(bottom: 10),
                                      padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
                                      constraints: const BoxConstraints(maxWidth: 520),
                                      decoration: BoxDecoration(
                                        color: isUser
                                            ? theme.colorScheme.primary
                                            : theme.colorScheme.surfaceContainerHighest,
                                        borderRadius: BorderRadius.circular(16),
                                      ),
                                      child: Text(
                                        text,
                                        style: TextStyle(
                                          color: isUser ? Colors.white : theme.colorScheme.onSurface,
                                          fontSize: 14.5,
                                        ),
                                      ),
                                    ),
                                  );
                                },
                              )
                        : SingleChildScrollView(
                            padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 12),
                            child: Column(
                              children: [
                                const SizedBox(height: 18),
                                _buildOrb(theme),
                                const SizedBox(height: 14),
                                _buildWaveform(theme),
                                const SizedBox(height: 14),
                                Text(
                                  _stateHeadline(),
                                  textAlign: TextAlign.center,
                                  style: theme.textTheme.titleMedium?.copyWith(
                                    fontWeight: FontWeight.w600,
                                  ),
                                ),
                                if (_transcript.isNotEmpty) ...[
                                  const SizedBox(height: 16),
                                  Container(
                                    padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
                                    decoration: BoxDecoration(
                                      color: theme.colorScheme.surfaceContainerHighest.withValues(alpha: 0.7),
                                      borderRadius: BorderRadius.circular(999),
                                    ),
                                    child: Text(
                                      _transcript,
                                      textAlign: TextAlign.center,
                                      style: theme.textTheme.bodyMedium?.copyWith(
                                        color: theme.colorScheme.onSurfaceVariant,
                                      ),
                                    ),
                                  ),
                                ],
                                if (_response.isNotEmpty) ...[
                                  const SizedBox(height: 18),
                                  ConstrainedBox(
                                    constraints: const BoxConstraints(maxWidth: 640),
                                    child: SelectableText(
                                      _response,
                                      textAlign: TextAlign.center,
                                      style: theme.textTheme.bodyLarge?.copyWith(height: 1.5),
                                    ),
                                  ),
                                ],
                                if (_uiState == VoiceState.error && _errorMsg.isNotEmpty) ...[
                                  const SizedBox(height: 16),
                                  Container(
                                    padding: const EdgeInsets.all(12),
                                    decoration: BoxDecoration(
                                      color: LiteAgentTokens.danger.withValues(alpha: 0.12),
                                      borderRadius: BorderRadius.circular(12),
                                    ),
                                    child: Row(
                                      mainAxisSize: MainAxisSize.min,
                                      children: [
                                        Flexible(
                                          child: Text(
                                            _errorMsg,
                                            style: const TextStyle(color: LiteAgentTokens.danger),
                                          ),
                                        ),
                                        const SizedBox(width: 8),
                                        FilledButton.tonal(
                                          onPressed: () => unawaited(_startListening()),
                                          child: const Text('Retry'),
                                        ),
                                      ],
                                    ),
                                  ),
                                ],
                                if (_pendingApproval != null) ...[
                                  const SizedBox(height: 16),
                                  ApprovalCard(
                                    approval: _pendingApproval!,
                                    onDecide: (decision, _, {rememberMode}) =>
                                        _decideApproval(decision, rememberMode: rememberMode),
                                  ),
                                ],
                              ],
                            ),
                          ),
                  ),
                  if (_showKeyboard)
                    Padding(
                      padding: const EdgeInsets.fromLTRB(16, 4, 16, 8),
                      child: Row(
                        children: [
                          Expanded(
                            child: TextField(
                              controller: _kbCtrl,
                              focusNode: _kbFocus,
                              textInputAction: TextInputAction.send,
                              decoration: const InputDecoration(
                                hintText: 'Type a command for Hey Lite…',
                              ),
                              onSubmitted: (val) {
                                final text = val.trim();
                                if (text.isEmpty) return;
                                _kbCtrl.clear();
                                _handleVoiceCommand(text);
                              },
                            ),
                          ),
                          const SizedBox(width: 8),
                          IconButton.filled(
                            icon: const Icon(Icons.arrow_upward_rounded),
                            onPressed: () {
                              final text = _kbCtrl.text.trim();
                              if (text.isEmpty) return;
                              _kbCtrl.clear();
                              _handleVoiceCommand(text);
                            },
                          ),
                        ],
                      ),
                    ),
                  Padding(
                    padding: const EdgeInsets.fromLTRB(12, 6, 12, 18),
                    child: Wrap(
                      alignment: WrapAlignment.center,
                      spacing: 8,
                      runSpacing: 8,
                      children: [
                        _buildControlButton(
                          icon: muted ? Icons.mic_off_rounded : Icons.mic_rounded,
                          label: muted ? 'Unmute' : 'Mute',
                          active: muted,
                          onTap: () {
                            widget.voiceController.setMuted(!muted);
                            setState(() {});
                          },
                        ),
                        _buildControlButton(
                          icon: Icons.keyboard_alt_outlined,
                          label: 'Type',
                          active: _showKeyboard,
                          onTap: () {
                            setState(() => _showKeyboard = !_showKeyboard);
                            if (_showKeyboard) {
                              WidgetsBinding.instance.addPostFrameCallback((_) => _kbFocus.requestFocus());
                            }
                          },
                        ),
                        _buildControlButton(
                          icon: Icons.close_rounded,
                          label: 'Close',
                          danger: true,
                          onTap: () => unawaited(_close()),
                        ),
                      ],
                    ),
                  ),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}
