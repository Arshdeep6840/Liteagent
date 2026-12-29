import 'dart:async';
import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../../core/api_client.dart';
import '../approvals/approval_card.dart';
import '../common/ui_components.dart';
import '../device_control/mobile_bridge.dart';
import 'mobile_wake_service.dart';
import 'voice_controller.dart';

/// Explicit 6-state lifecycle for the Gemini-style LiteAgent floating assistant.
enum FloatingAssistantState {
  idle,
  activating,
  options,
  listening,
  processing,
  responding,
  expanded,
}

/// Custom original LiteAgent robot mascot & neon purple/blue/cyan halo logo.
class LiteAgentRobotLogo extends StatefulWidget {
  final double size;
  final bool showHalo;
  final bool showRings;
  final bool animate;

  const LiteAgentRobotLogo({
    super.key,
    this.size = 64,
    this.showHalo = true,
    this.showRings = false,
    this.animate = true,
  });

  @override
  State<LiteAgentRobotLogo> createState() => _LiteAgentRobotLogoState();
}

class _LiteAgentRobotLogoState extends State<LiteAgentRobotLogo>
    with SingleTickerProviderStateMixin {
  AnimationController? _ctrl;

  @override
  void initState() {
    super.initState();
    if (widget.animate) {
      _ctrl = AnimationController(
        vsync: this,
        duration: const Duration(milliseconds: 3200),
      )..repeat();
    }
  }

  @override
  void dispose() {
    _ctrl?.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final ctrl = _ctrl;
    if (ctrl == null) {
      return SizedBox(
        width: widget.size,
        height: widget.size,
        child: CustomPaint(
          painter: _LiteAgentRobotPainter(
            phase: 0.3,
            showHalo: widget.showHalo,
            showRings: widget.showRings,
          ),
        ),
      );
    }
    return RepaintBoundary(
      child: AnimatedBuilder(
        animation: ctrl,
        builder: (_, __) => SizedBox(
          width: widget.size,
          height: widget.size,
          child: CustomPaint(
            painter: _LiteAgentRobotPainter(
              phase: ctrl.value * 2 * math.pi,
              showHalo: widget.showHalo,
              showRings: widget.showRings,
            ),
          ),
        ),
      ),
    );
  }
}

class _LiteAgentRobotPainter extends CustomPainter {
  final double phase;
  final bool showHalo;
  final bool showRings;

  const _LiteAgentRobotPainter({
    required this.phase,
    required this.showHalo,
    required this.showRings,
  });

  @override
  void paint(Canvas canvas, Size size) {
    final cx = size.width / 2;
    final cy = size.height / 2;
    final base = math.min(size.width, size.height);
    final bodyRadius = showHalo ? base * 0.30 : base * 0.44;
    final breathe = 1.0 + math.sin(phase) * 0.03;

    if (showHalo) {
      // Soft outer neon purple/blue/cyan glow
      canvas.drawCircle(
        Offset(cx, cy),
        base * 0.50,
        Paint()
          ..shader = const RadialGradient(
            colors: [
              Color(0xB47C3AED),
              Color(0x7838BDF8),
              Color(0x0038BDF8),
            ],
            stops: [0.35, 0.72, 1.0],
          ).createShader(Rect.fromCircle(center: Offset(cx, cy), radius: base * 0.50)),
      );

      if (showRings) {
        for (var i = 0; i < 3; i++) {
          final prog = ((phase / (2 * math.pi)) + i / 3) % 1.0;
          final r = bodyRadius * (1.08 + prog * 0.72);
          final alpha = ((1.0 - prog) * 0.72).clamp(0.0, 1.0);
          canvas.drawCircle(
            Offset(cx, cy),
            r,
            Paint()
              ..style = PaintingStyle.stroke
              ..strokeWidth = base * 0.02
              ..color = (i.isEven ? const Color(0xFF38BDF8) : const Color(0xFFA855F7))
                  .withValues(alpha: alpha),
          );
        }
      }

      // Gradient circular rim
      canvas.drawCircle(
        Offset(cx, cy),
        bodyRadius * 1.12 * breathe,
        Paint()
          ..shader = const LinearGradient(
            begin: Alignment.topLeft,
            end: Alignment.bottomRight,
            colors: [Color(0xFF8B5CF6), Color(0xFF3B82F6), Color(0xFF22D3EE)],
          ).createShader(Rect.fromCircle(center: Offset(cx, cy), radius: bodyRadius * 1.15)),
      );
    }

    // Robot mascot head
    final r = bodyRadius * 0.86;
    final headCy = cy + r * 0.08;

    // Antenna
    canvas.drawLine(
      Offset(cx, headCy - r * 0.72),
      Offset(cx, headCy - r * 1.08),
      Paint()
        ..color = const Color(0xFF93C5FD)
        ..strokeWidth = r * 0.14
        ..strokeCap = StrokeCap.round,
    );
    canvas.drawCircle(
      Offset(cx, headCy - r * 1.14),
      r * 0.17,
      Paint()..color = const Color(0xFF38BDF8),
    );
    canvas.drawCircle(
      Offset(cx - r * 0.04, headCy - r * 1.18),
      r * 0.06,
      Paint()..color = Colors.white,
    );

    // Side ears
    final earPaint = Paint()..color = const Color(0xFF3B82F6);
    final earW = r * 0.22;
    final earH = r * 0.44;
    canvas.drawRRect(
      RRect.fromRectAndRadius(
        Rect.fromLTWH(cx - r * 1.02, headCy - earH / 2, earW, earH),
        Radius.circular(earW / 2),
      ),
      earPaint,
    );
    canvas.drawRRect(
      RRect.fromRectAndRadius(
        Rect.fromLTWH(cx + r * 1.02 - earW, headCy - earH / 2, earW, earH),
        Radius.circular(earW / 2),
      ),
      earPaint,
    );

    // Glossy white rounded head shell
    final headRect = Rect.fromLTRB(cx - r * 0.88, headCy - r * 0.72, cx + r * 0.88, headCy + r * 0.72);
    canvas.drawRRect(
      RRect.fromRectAndRadius(headRect, Radius.circular(r * 0.56)),
      Paint()
        ..shader = const LinearGradient(
          begin: Alignment.topCenter,
          end: Alignment.bottomCenter,
          colors: [Colors.white, Color(0xFFE2E8F0)],
        ).createShader(headRect),
    );

    // Dark navy visor
    final visorRect = Rect.fromLTRB(cx - r * 0.66, headCy - r * 0.42, cx + r * 0.66, headCy + r * 0.40);
    canvas.drawRRect(
      RRect.fromRectAndRadius(visorRect, Radius.circular(r * 0.34)),
      Paint()..color = const Color(0xFF0F172A),
    );

    // Expressive cyan-white pill eyes
    final eyeScaleY = math.sin(phase + 1.2) > 0.96 ? 0.25 : 1.0;
    final eyeW = r * 0.22;
    final eyeH = r * 0.30 * eyeScaleY;
    final eyeY = headCy - r * 0.01;
    final eyePaint = Paint()..color = const Color(0xFFE0F2FE);
    canvas.drawRRect(
      RRect.fromRectAndRadius(
        Rect.fromCenter(center: Offset(cx - r * 0.30, eyeY), width: eyeW, height: eyeH),
        Radius.circular(eyeW / 2),
      ),
      eyePaint,
    );
    canvas.drawRRect(
      RRect.fromRectAndRadius(
        Rect.fromCenter(center: Offset(cx + r * 0.30, eyeY), width: eyeW, height: eyeH),
        Radius.circular(eyeW / 2),
      ),
      eyePaint,
    );
  }

  @override
  bool shouldRepaint(covariant _LiteAgentRobotPainter old) =>
      old.phase != phase || old.showHalo != showHalo || old.showRings != showRings;
}

/// Graceful in-app Gemini-style floating assistant overlay (used when
/// `SYSTEM_ALERT_WINDOW` isn't granted, or on iOS/Desktop).
///
/// Reuses [MobileVoiceStreamController], [VoiceService], [LiteAgentApiClient],
/// and [ApprovalCard] — zero duplicate AI or voice backends.
class FloatingLiteAgentOverlay extends StatefulWidget {
  final LiteAgentApiClient apiClient;
  final MobileVoiceStreamController voiceController;
  final VoiceService voiceService;
  final String? Function() sessionIdGetter;
  final ValueChanged<String>? onSessionChanged;
  final VoidCallback? onOpenSettings;
  final VoidCallback? onTurnCompleted;

  const FloatingLiteAgentOverlay({
    super.key,
    required this.apiClient,
    required this.voiceController,
    required this.voiceService,
    required this.sessionIdGetter,
    this.onSessionChanged,
    this.onOpenSettings,
    this.onTurnCompleted,
  });

  @override
  State<FloatingLiteAgentOverlay> createState() => _FloatingLiteAgentOverlayState();
}

class _FloatingLiteAgentOverlayState extends State<FloatingLiteAgentOverlay>
    with SingleTickerProviderStateMixin {
  late final AnimationController _waveCtrl;
  final TextEditingController _typeCtrl = TextEditingController();

  FloatingAssistantState _state = FloatingAssistantState.idle;
  bool _dockedRight = true;
  double _bottomOffset = 148;
  bool _showTypeInput = false;
  bool _speaking = false;
  String _prompt = '';
  String _response = '';
  Map<String, dynamic>? _pendingApproval;
  StreamSubscription<SseEvent>? _chatSub;

  @override
  void initState() {
    super.initState();
    // Low-RAM/CPU optimization: only tick _waveCtrl during active animations.
    _waveCtrl = AnimationController(
      vsync: this,
      duration: const Duration(milliseconds: 1100),
    );
    widget.voiceController.addListener(_onVoiceChange);
  }

  void _syncWaveTicker() {
    final active = _state == FloatingAssistantState.activating ||
        _state == FloatingAssistantState.listening ||
        _state == FloatingAssistantState.processing;
    if (active) {
      if (!_waveCtrl.isAnimating) _waveCtrl.repeat();
    } else if (_waveCtrl.isAnimating) {
      _waveCtrl.stop();
    }
  }

  void _onVoiceChange() {
    if (!mounted) return;
    if (_state == FloatingAssistantState.listening &&
        !widget.voiceController.isListening &&
        widget.voiceController.state == VoiceState.processing) {
      setState(() => _state = FloatingAssistantState.processing);
    } else {
      setState(() {});
    }
  }

  void _setState(FloatingAssistantState next) {
    if (!mounted) return;
    setState(() {
      _state = next;
      if (next == FloatingAssistantState.idle) _showTypeInput = false;
    });
    _syncWaveTicker();
    if (next == FloatingAssistantState.listening ||
        next == FloatingAssistantState.processing ||
        next == FloatingAssistantState.responding) {
      widget.voiceController.setOverlayCommandHandler(_runCommand);
    } else if (next == FloatingAssistantState.idle) {
      widget.voiceController.setOverlayCommandHandler(null);
    }
  }

  Future<void> _startVoice() async {
    HapticFeedback.lightImpact();
    _setState(FloatingAssistantState.activating);
    await Future<void>.delayed(const Duration(milliseconds: 220));
    if (!mounted) return;
    _setState(FloatingAssistantState.listening);
    await widget.voiceController.togglePushToTalk();
  }

  void _runCommand(String raw) {
    final clean = raw.trim();
    if (!mounted || clean.isEmpty) return;
    unawaited(_chatSub?.cancel());
    unawaited(widget.voiceService.stopSpeaking());
    _speaking = false;
    setState(() {
      _prompt = clean;
      _response = '';
      _pendingApproval = null;
      _showTypeInput = false;
      _state = FloatingAssistantState.processing;
    });
    _syncWaveTicker();

    final buf = StringBuffer();
    _chatSub = widget.apiClient
        .streamChat(prompt: clean, sessionId: widget.sessionIdGetter())
        .listen(
      (ev) {
        if (!mounted) return;
        if (ev.event == 'status') {
          final sid = ev.data['session_id']?.toString();
          if (sid != null && sid.isNotEmpty) widget.onSessionChanged?.call(sid);
        } else if (ev.event == 'approval_required') {
          setState(() {
            _pendingApproval = Map<String, dynamic>.from(ev.data);
            _state = FloatingAssistantState.responding;
          });
        } else if (ev.event == 'token') {
          buf.write('${ev.data['delta'] ?? ''}');
          setState(() {
            _response = buf.toString();
            _state = FloatingAssistantState.responding;
          });
        } else if (ev.event == 'error') {
          setState(() {
            _response = '${ev.data['message'] ?? 'Request failed'}';
            _state = FloatingAssistantState.responding;
          });
        }
      },
      onError: (Object err) {
        _chatSub = null;
        if (!mounted) return;
        setState(() {
          _response = 'Could not reach Hub: $err';
          _state = FloatingAssistantState.responding;
        });
      },
      onDone: () {
        _chatSub = null;
        if (!mounted) return;
        final finalReply = buf.toString().trim();
        if (finalReply.isNotEmpty) {
          widget.onTurnCompleted?.call();
          unawaited(_speakReply(finalReply));
        }
      },
      cancelOnError: true,
    );
  }

  Future<void> _speakReply(String text) async {
    final cleaned = text
        .replaceAll(RegExp(r'```[\s\S]*?```'), ' Code block available in chat. ')
        .replaceAll(RegExp(r'[#*_`>~]'), '')
        .trim();
    if (cleaned.isEmpty) return;
    setState(() => _speaking = true);
    await widget.voiceService.speak(cleaned);
    await Future<void>.delayed(Duration(milliseconds: (cleaned.length * 40).clamp(1000, 9000)));
    if (mounted) setState(() => _speaking = false);
  }

  BoxDecoration _glassCardDecoration({double radius = 26}) {
    return BoxDecoration(
      borderRadius: BorderRadius.circular(radius),
      gradient: const LinearGradient(
        begin: Alignment.topLeft,
        end: Alignment.bottomRight,
        colors: [
          Color(0xEFF1F5FF),
          Color(0xECE6E9FF),
          Color(0xE8DFF4FF),
        ],
      ),
      border: Border.all(color: const Color(0xB3A5B4FC), width: 1.2),
      boxShadow: const [
        BoxShadow(
          color: Color(0x406366F1),
          blurRadius: 26,
          offset: Offset(0, 8),
        ),
      ],
    );
  }

  Widget _buildWaveBars({int count = 13, double maxH = 38}) {
    const palette = [
      Color(0xFF22D3EE),
      Color(0xFF3B82F6),
      Color(0xFF6366F1),
      Color(0xFFA855F7),
      Color(0xFFEC4899),
    ];
    return AnimatedBuilder(
      animation: _waveCtrl,
      builder: (_, __) {
        final t = _waveCtrl.value * 2 * math.pi;
        final rms = widget.voiceController.audioLevel;
        return SizedBox(
          height: maxH + 8,
          child: Row(
            mainAxisSize: MainAxisSize.min,
            children: List.generate(count, (i) {
              final norm = (i - (count - 1) / 2) / (count / 2);
              final env = math.max(0.22, 1.0 - norm * norm * 0.72);
              final amp = (0.35 + rms * 0.65) *
                  env *
                  (0.45 + 0.55 * math.sin(t + i * 0.65).abs());
              return Container(
                width: 4,
                height: 8 + amp * maxH,
                margin: const EdgeInsets.symmetric(horizontal: 2),
                decoration: BoxDecoration(
                  color: palette[(i * palette.length) ~/ count],
                  borderRadius: BorderRadius.circular(999),
                ),
              );
            }),
          ),
        );
      },
    );
  }

  Widget _buildPopupContent() {
    switch (_state) {
      case FloatingAssistantState.idle:
        return const SizedBox.shrink();

      case FloatingAssistantState.activating:
        return Container(
          width: 224,
          padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 12),
          decoration: _glassCardDecoration(radius: 22),
          child: Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              _buildWaveBars(count: 5, maxH: 18),
              const SizedBox(width: 12),
              const Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                mainAxisSize: MainAxisSize.min,
                children: [
                  Text(
                    'Hey Lite',
                    style: TextStyle(
                      fontSize: 14.5,
                      fontWeight: FontWeight.w700,
                      color: Color(0xFF0F172A),
                    ),
                  ),
                  Text(
                    'Listening...',
                    style: TextStyle(fontSize: 12.5, color: Color(0xFF334155)),
                  ),
                ],
              ),
            ],
          ),
        );

      case FloatingAssistantState.options:
        return Container(
          width: 292,
          padding: const EdgeInsets.fromLTRB(18, 14, 18, 18),
          decoration: _glassCardDecoration(radius: 28),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Stack(
                children: [
                  const Center(
                    child: LiteAgentRobotLogo(size: 72, showHalo: false),
                  ),
                  Positioned(
                    right: 0,
                    top: 0,
                    child: IconButton(
                      visualDensity: VisualDensity.compact,
                      icon: const Icon(Icons.close_rounded, color: Color(0xFF475569), size: 20),
                      onPressed: () => _setState(FloatingAssistantState.idle),
                    ),
                  ),
                ],
              ),
              const SizedBox(height: 2),
              const Text(
                'How can I help you?',
                style: TextStyle(
                  fontSize: 16.5,
                  fontWeight: FontWeight.w700,
                  color: Color(0xFF0F172A),
                ),
              ),
              const SizedBox(height: 12),
              if (_showTypeInput) ...[
                Container(
                  padding: const EdgeInsets.only(left: 14, right: 4),
                  decoration: BoxDecoration(
                    color: Colors.white,
                    borderRadius: BorderRadius.circular(999),
                    border: Border.all(color: const Color(0xFF60A5FA)),
                  ),
                  child: Row(
                    children: [
                      Expanded(
                        child: TextField(
                          controller: _typeCtrl,
                          style: const TextStyle(color: Color(0xFF0F172A), fontSize: 13.5),
                          decoration: const InputDecoration(
                            hintText: 'Ask Hey Lite…',
                            hintStyle: TextStyle(color: Color(0xFF94A3B8)),
                            border: InputBorder.none,
                            enabledBorder: InputBorder.none,
                            focusedBorder: InputBorder.none,
                            isDense: true,
                          ),
                          onSubmitted: (val) {
                            final txt = val.trim();
                            if (txt.isNotEmpty) {
                              _typeCtrl.clear();
                              _runCommand(txt);
                            }
                          },
                        ),
                      ),
                      IconButton(
                        icon: const Icon(Icons.arrow_upward_rounded, color: Color(0xFF2563EB)),
                        onPressed: () {
                          final txt = _typeCtrl.text.trim();
                          if (txt.isNotEmpty) {
                            _typeCtrl.clear();
                            _runCommand(txt);
                          }
                        },
                      ),
                    ],
                  ),
                ),
                const SizedBox(height: 12),
              ],
              Row(
                mainAxisAlignment: MainAxisAlignment.spaceEvenly,
                children: [
                  _optionButton(
                    icon: Icons.chat_bubble_outline_rounded,
                    label: 'Chat',
                    onTap: () => setState(() => _showTypeInput = !_showTypeInput),
                  ),
                  _optionButton(
                    icon: Icons.mic_none_rounded,
                    label: 'Voice',
                    onTap: _startVoice,
                  ),
                  _optionButton(
                    icon: Icons.settings_outlined,
                    label: 'Settings',
                    onTap: () {
                      _setState(FloatingAssistantState.idle);
                      widget.onOpenSettings?.call();
                    },
                  ),
                ],
              ),
            ],
          ),
        );

      case FloatingAssistantState.listening:
        final muted = widget.voiceController.isMuted;
        return Container(
          width: 284,
          padding: const EdgeInsets.fromLTRB(16, 10, 16, 16),
          decoration: _glassCardDecoration(radius: 28),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Row(
                children: [
                  IconButton(
                    tooltip: muted ? 'Unmute' : 'Mute',
                    icon: Icon(
                      muted ? Icons.mic_off_rounded : Icons.mic_rounded,
                      color: muted ? const Color(0xFFDC2626) : const Color(0xFF1E293B),
                    ),
                    onPressed: () {
                      widget.voiceController.setMuted(!muted);
                      setState(() {});
                    },
                  ),
                  const Spacer(),
                  IconButton(
                    tooltip: 'Close',
                    icon: const Icon(Icons.close_rounded, color: Color(0xFF334155)),
                    onPressed: () {
                      unawaited(widget.voiceController.cancelListening());
                      _setState(FloatingAssistantState.idle);
                    },
                  ),
                ],
              ),
              GestureDetector(
                onTap: () => unawaited(widget.voiceController.finishListening()),
                child: _buildWaveBars(count: 13, maxH: 38),
              ),
              const SizedBox(height: 8),
              Text(
                muted ? 'Muted' : 'Listening...',
                style: const TextStyle(
                  fontSize: 14,
                  fontWeight: FontWeight.w600,
                  color: Color(0xFF1E293B),
                ),
              ),
            ],
          ),
        );

      case FloatingAssistantState.processing:
        return Container(
          width: 298,
          padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
          decoration: _glassCardDecoration(radius: 999),
          child: Row(
            children: [
              const LiteAgentRobotLogo(size: 40, showHalo: false),
              const SizedBox(width: 10),
              Expanded(
                child: Text(
                  _prompt.isNotEmpty ? _prompt : 'Thinking...',
                  maxLines: 2,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(
                    fontSize: 13.5,
                    fontWeight: FontWeight.w600,
                    color: Color(0xFF0F172A),
                  ),
                ),
              ),
              const SizedBox(width: 8),
              AnimatedBuilder(
                animation: _waveCtrl,
                builder: (_, __) {
                  final t = _waveCtrl.value * 2 * math.pi;
                  return Row(
                    mainAxisSize: MainAxisSize.min,
                    children: List.generate(3, (i) {
                      final op = 0.25 + 0.75 * math.sin(t + i * 0.9).abs();
                      return Container(
                        width: 6,
                        height: 6,
                        margin: const EdgeInsets.only(right: 3),
                        decoration: BoxDecoration(
                          shape: BoxShape.circle,
                          color: const Color(0xFF4F46E5).withValues(alpha: op),
                        ),
                      );
                    }),
                  );
                },
              ),
            ],
          ),
        );

      case FloatingAssistantState.responding:
      case FloatingAssistantState.expanded:
        final expanded = _state == FloatingAssistantState.expanded;
        return Container(
          width: expanded ? 326 : 302,
          padding: const EdgeInsets.all(14),
          decoration: _glassCardDecoration(radius: 26),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                children: [
                  const LiteAgentRobotLogo(size: 28, showHalo: false, animate: false),
                  const SizedBox(width: 8),
                  Expanded(
                    child: Text(
                      _prompt.isNotEmpty ? _prompt : 'LiteAgent',
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(
                        fontSize: 14,
                        fontWeight: FontWeight.w700,
                        color: Color(0xFF0F172A),
                      ),
                    ),
                  ),
                  IconButton(
                    visualDensity: VisualDensity.compact,
                    tooltip: expanded ? 'Collapse' : 'Expand',
                    icon: Icon(
                      expanded ? Icons.keyboard_arrow_down_rounded : Icons.keyboard_arrow_up_rounded,
                      color: const Color(0xFF334155),
                    ),
                    onPressed: () => _setState(
                      expanded
                          ? FloatingAssistantState.responding
                          : FloatingAssistantState.expanded,
                    ),
                  ),
                  IconButton(
                    visualDensity: VisualDensity.compact,
                    tooltip: 'Close',
                    icon: const Icon(Icons.close_rounded, color: Color(0xFF334155), size: 20),
                    onPressed: () {
                      unawaited(widget.voiceService.stopSpeaking());
                      _speaking = false;
                      _setState(FloatingAssistantState.idle);
                    },
                  ),
                ],
              ),
              const SizedBox(height: 6),
              ConstrainedBox(
                constraints: BoxConstraints(maxHeight: expanded ? 280 : 120),
                child: SingleChildScrollView(
                  child: LinkifiedSelectableText(
                    text: _response.isNotEmpty ? _response : 'Done.',
                    style: const TextStyle(
                      fontSize: 13.5,
                      height: 1.4,
                      color: Color(0xFF1E293B),
                    ),
                    linkColor: const Color(0xFF2563EB),
                  ),
                ),
              ),
              if (_pendingApproval != null) ...[
                const SizedBox(height: 8),
                ApprovalCard(
                  approval: _pendingApproval!,
                  onDecide: (decision, _, {rememberMode}) async {
                    final ap = _pendingApproval;
                    setState(() => _pendingApproval = null);
                    if (ap == null) return;
                    await widget.apiClient.decideApproval(
                      approvalId: '${ap['approval_id'] ?? ''}',
                      decision: decision,
                      rememberMode: rememberMode,
                    );
                  },
                ),
              ],
              const SizedBox(height: 10),
              Wrap(
                spacing: 6,
                runSpacing: 6,
                children: [
                  _pillAction(
                    icon: Icons.copy_rounded,
                    label: 'Copy',
                    onTap: () {
                      Clipboard.setData(ClipboardData(text: _response));
                      HapticFeedback.selectionClick();
                    },
                  ),
                  _pillAction(
                    icon: _speaking ? Icons.stop_rounded : Icons.volume_up_outlined,
                    label: _speaking ? 'Stop' : 'Speak',
                    onTap: () {
                      if (_speaking) {
                        unawaited(widget.voiceService.stopSpeaking());
                        setState(() => _speaking = false);
                      } else {
                        unawaited(_speakReply(_response));
                      }
                    },
                  ),
                  _pillAction(
                    icon: Icons.share_outlined,
                    label: 'Share',
                    onTap: () => MobileDeviceBridge.shareText(_response),
                  ),
                ],
              ),
            ],
          ),
        );
    }
  }

  Widget _optionButton({
    required IconData icon,
    required String label,
    required VoidCallback onTap,
  }) {
    return InkWell(
      borderRadius: BorderRadius.circular(14),
      onTap: onTap,
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          Container(
            width: 50,
            height: 50,
            decoration: BoxDecoration(
              shape: BoxShape.circle,
              color: Colors.white.withValues(alpha: 0.85),
              border: Border.all(color: const Color(0x99CBD5E1)),
            ),
            child: Icon(icon, color: const Color(0xFF1E293B), size: 22),
          ),
          const SizedBox(height: 6),
          Text(
            label,
            style: const TextStyle(
              fontSize: 12,
              fontWeight: FontWeight.w600,
              color: Color(0xFF1E293B),
            ),
          ),
        ],
      ),
    );
  }

  Widget _pillAction({
    required IconData icon,
    required String label,
    required VoidCallback onTap,
  }) {
    return InkWell(
      borderRadius: BorderRadius.circular(999),
      onTap: onTap,
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 11, vertical: 6),
        decoration: BoxDecoration(
          color: Colors.white.withValues(alpha: 0.85),
          borderRadius: BorderRadius.circular(999),
          border: Border.all(color: const Color(0x99CBD5E1)),
        ),
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            Icon(icon, size: 15, color: const Color(0xFF1E293B)),
            const SizedBox(width: 4),
            Text(
              label,
              style: const TextStyle(
                fontSize: 12,
                fontWeight: FontWeight.w600,
                color: Color(0xFF1E293B),
              ),
            ),
          ],
        ),
      ),
    );
  }

  @override
  void dispose() {
    widget.voiceController.setOverlayCommandHandler(null);
    widget.voiceController.removeListener(_onVoiceChange);
    _chatSub?.cancel();
    _waveCtrl.dispose();
    _typeCtrl.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final screen = MediaQuery.of(context).size;
    final safeBottom = MediaQuery.of(context).padding.bottom;
    final clampedBottom = _bottomOffset
        .clamp(safeBottom + 78, math.max(safeBottom + 120, screen.height - 130))
        .toDouble();
    final showPopup = _state != FloatingAssistantState.idle;

    return Stack(
      children: [
        if (showPopup)
          Positioned(
            bottom: clampedBottom + 76,
            left: 14,
            right: 14,
            child: Align(
              alignment: _dockedRight ? Alignment.bottomRight : Alignment.bottomLeft,
              child: AnimatedSwitcher(
                duration: const Duration(milliseconds: 220),
                transitionBuilder: (child, anim) => FadeTransition(
                  opacity: anim,
                  child: ScaleTransition(
                    scale: Tween<double>(begin: 0.92, end: 1.0).animate(
                      CurvedAnimation(parent: anim, curve: Curves.easeOutBack),
                    ),
                    child: child,
                  ),
                ),
                child: KeyedSubtree(
                  key: ValueKey(
                    _state == FloatingAssistantState.expanded
                        ? FloatingAssistantState.responding
                        : _state,
                  ),
                  child: _buildPopupContent(),
                ),
              ),
            ),
          ),
        Positioned(
          bottom: clampedBottom,
          right: _dockedRight ? 10 : null,
          left: _dockedRight ? null : 10,
          child: GestureDetector(
            onPanUpdate: (details) {
              setState(() {
                _bottomOffset = (clampedBottom - details.delta.dy)
                    .clamp(safeBottom + 78, math.max(safeBottom + 120, screen.height - 130));
              });
            },
            onPanEnd: (details) {
              final globalX = _dockedRight ? screen.width - 42 : 42.0;
              final thrownLeft = details.velocity.pixelsPerSecond.dx < -220;
              final thrownRight = details.velocity.pixelsPerSecond.dx > 220;
              setState(() {
                if (thrownLeft) {
                  _dockedRight = false;
                } else if (thrownRight) {
                  _dockedRight = true;
                } else {
                  _dockedRight = globalX >= screen.width / 2;
                }
              });
            },
            onTap: () {
              HapticFeedback.selectionClick();
              if (_state == FloatingAssistantState.idle) {
                _setState(FloatingAssistantState.options);
              } else {
                _setState(FloatingAssistantState.idle);
              }
            },
            child: Semantics(
              button: true,
              label: 'LiteAgent Floating Assistant',
              child: LiteAgentRobotLogo(
                size: 66,
                showHalo: true,
                animate: _state == FloatingAssistantState.activating ||
                    _state == FloatingAssistantState.listening,
                showRings: _state == FloatingAssistantState.activating ||
                    _state == FloatingAssistantState.listening,
              ),
            ),
          ),
        ),
      ],
    );
  }
}
