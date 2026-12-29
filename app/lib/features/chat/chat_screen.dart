import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:receive_sharing_intent/receive_sharing_intent.dart';

import '../../core/api_client.dart';
import '../../core/secure_storage.dart';
import '../../core/theme.dart';
import '../approvals/approval_card.dart';
import '../automation/jobs_screen.dart';
import '../common/glass_orb.dart';
import '../common/ui_components.dart';
import '../device_control/mobile_bridge.dart';
import '../history/history_screen.dart';
import '../notifications/local_notification_service.dart';
import '../notifications/notification_controller.dart';
import '../notifications/notification_models.dart';
import '../notifications/notification_panel.dart';
import '../offline/canonical_sync.dart';
import '../offline/connectivity.dart';
import '../offline/local_llm.dart';
import '../offline/local_provider.dart';
import '../offline/local_tools.dart';
import '../offline/resource_orchestrator.dart';
import '../offline/sync_service.dart';
import '../offline/task_queue.dart';
import '../profile/developer_profile.dart';
import '../settings/settings_sheet.dart';
import '../tools/tools_hub_screen.dart';
import '../voice/floating_assistant.dart';
import '../voice/mobile_wake_service.dart';
import '../voice/voice_assistant_screen.dart';
import '../voice/voice_controller.dart';
import '../voice/voice_settings_screen.dart';

class ChatScreen extends StatefulWidget {
  final LiteAgentApiClient apiClient;
  final SecureConfigStore configStore;
  final HubConnectivityWatcher? connectivityWatcher;
  final OfflineLocalLlmService? localLlm;
  final OfflineTaskQueue? taskQueue;
  final ThemeController? themeController;
  final OfflineSyncService? syncService;
  final LocalToolRuntime? localToolRuntime;
  final LocalResourceOrchestrator? resourceOrchestrator;
  final VoiceService? voiceService;

  const ChatScreen({
    super.key,
    required this.apiClient,
    required this.configStore,
    this.connectivityWatcher,
    this.localLlm,
    this.taskQueue,
    this.themeController,
    this.syncService,
    this.localToolRuntime,
    this.resourceOrchestrator,
    this.voiceService,
  });

  @override
  State<ChatScreen> createState() => _ChatScreenState();
}

class _ChatScreenState extends State<ChatScreen> with WidgetsBindingObserver {
  final _promptCtrl = TextEditingController();
  final _scrollCtrl = ScrollController();
  final _notifier = LocalApprovalNotifier();
  final _localNotifs = LocalNotificationService();
  late final NotificationController _notificationCtrl;
  final List<Map<String, dynamic>> _sessions = [];
  final List<Map<String, dynamic>> _items = [];
  final List<Map<String, dynamic>> _approvals = [];
  final Set<String> _resolvedApprovalIds = {};
  final List<String> _pendingImagesB64 = [];

  late final HubConnectivityWatcher _watcher;
  late final OfflineTaskQueue _taskQueue;
  late final DeveloperProfileController _profileCtrl;
  LocalAgentRunner? _localRunner;
  OfflineLocalLlmService? _activeLlm;
  late final VoiceService _voice;
  late final MobileVoiceStreamController _mobileVoice;
  late final LocalResourceOrchestrator _resources;
  StreamSubscription<SseEvent>? _chatSub;
  StreamSubscription<SseEvent>? _eventsSub;
  StreamSubscription<String>? _localSub;
  StreamSubscription<LocalAgentEvent>? _localAgentSub;
  StreamSubscription<List<SharedMediaFile>>? _shareSub;
  Timer? _tokenFlushTimer;
  final StringBuffer _tokenBuf = StringBuffer();

  int _tabIndex = 0;
  String? _sessionId;
  String? _sessionTitle;
  String? _taskRunId;
  String? _lastUserPrompt;
  String _routePreference = 'auto';
  String? _modelOverride;
  String? _defaultModel;
  String _genStage = '';
  bool _streaming = false;
  bool _authValid = false;
  bool _speakReplies = false;
  bool _syncing = false;
  bool _voiceOverlayOpen = false;
  final bool _showTopics = true;

  static const _shortcuts = <(String, String)>[
    ('Status', 'Get my PC system status'),
    ('Code', 'Write a clean Python script to organize files by extension'),
    ('Summary', 'Summarize the latest notes in my workspace'),
    ('Search', 'Search the web for the latest local LLM updates'),
    ('Files', 'List files in my workspace and highlight key docs'),
    ('Tasks', 'Check my PC CPU, RAM, and free disk space'),
  ];

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _notificationCtrl = NotificationController(
      apiClient: widget.apiClient,
      presenter: _localNotifs,
    );
    _taskQueue = widget.taskQueue ?? OfflineTaskQueue();
    _profileCtrl = DeveloperProfileController(apiClient: widget.apiClient)..start();
    _voice = widget.voiceService ??
        VoiceService(
          hubClient: VoiceLoopClient(
            baseUrl: widget.apiClient.baseUrl,
            apiToken: widget.apiClient.apiToken,
          ),
          local: NativeLocalVoiceAdapter(),
          resources: widget.resourceOrchestrator,
        );
    _mobileVoice = MobileVoiceStreamController(
      baseUrlGetter: () => widget.apiClient.baseUrl,
      apiTokenGetter: () => widget.apiClient.apiToken,
      fallbackVoice: _voice,
      onCommand: (cmd) {
        if (!mounted || _streaming) return;
        _promptCtrl.text = cmd;
        _promptCtrl.selection = TextSelection.collapsed(offset: cmd.length);
        _send(cmd);
      },
      onToast: (msg) {
        if (!mounted) return;
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text(msg), duration: const Duration(seconds: 3)),
        );
      },
      onOpenOverlayRequested: () {
        if (!mounted) return;
        unawaited(_openVoiceAssistant());
      },
      onOpenSettingsRequested: () {
        if (!mounted) return;
        Navigator.of(context).push(
          MaterialPageRoute(
            builder: (_) => VoiceSettingsScreen(
              apiClient: widget.apiClient,
              onSettingsChanged: () => unawaited(_mobileVoice.syncWithHub()),
            ),
          ),
        );
      },
    );
    _resources = widget.resourceOrchestrator ?? _voice.resources;
    _activeLlm = widget.localLlm;
    _syncLocalRunner();
    _watcher = widget.connectivityWatcher ??
        HubConnectivityWatcher(
          apiClient: widget.apiClient,
          onReconnect: () async {
            // Background sync first: never touches/loads the local LLM weights.
            await _runSync();
            await _bootstrap();
            await _profileCtrl.refresh();
            await _taskQueue.flushAll(widget.apiClient);
            if (_sessionId != null) await _selectSession(_sessionId!);
            await _notificationCtrl.reconnectNow();
          },
        );
    _watcher.addListener(_onConnectivityChanged);
    _watcher.start();
    _notifier.init();
    unawaited(_localNotifs.init(onTap: _handleLocalNotificationTap));
    unawaited(_notificationCtrl.start());
    _bootstrap();
    if (widget.syncService != null) unawaited(_runSync());

    try {
      _shareSub = ReceiveSharingIntent.instance.getMediaStream().listen(
        _handleSharedFiles,
        onError: (_) {},
      );
      ReceiveSharingIntent.instance.getInitialMedia().then(
        _handleSharedFiles,
        onError: (_) {},
      );
    } catch (_) {
      // Desktop / test environments without share intent plugin
    }
  }

  void _syncLocalRunner() {
    final llm = _activeLlm;
    _localRunner = llm == null
        ? null
        : LocalAgentRunner(
            provider: LocalLlmProvider(llm: llm),
            toolRuntime: widget.localToolRuntime,
          );
  }

  void _handleLocalLlmChanged(OfflineLocalLlmService? next) {
    final old = _activeLlm;
    if (old != null && old != next) {
      unawaited(old.disposeWeights());
    }
    if (_resources.isRegistered('llm')) _resources.unregister('llm');
    if (next != null) {
      _resources.register(
        ManagedLocalResource(
          id: 'llm',
          kind: LocalResourceKind.llm,
          load: next.ensureLoaded,
          unload: next.disposeWeights,
          isLoaded: () => next.isLoaded,
        ),
      );
    }
    if (!mounted) {
      _activeLlm = next;
      _syncLocalRunner();
      return;
    }
    setState(() {
      _activeLlm = next;
      _syncLocalRunner();
    });
  }

  void _onConnectivityChanged() {
    if (mounted) setState(() {});
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) {
      _watcher.start();
      _profileCtrl.refresh();
      unawaited(_notificationCtrl.reconnectNow());
      unawaited(_mobileVoice.resumeFromBackground());
    } else if (state == AppLifecycleState.paused || state == AppLifecycleState.detached) {
      _watcher.pause();
      unawaited(_mobileVoice.pauseForBackground());
    }
  }

  @override
  void didHaveMemoryPressure() {
    // Low-RAM: immediately evict cached decoded bitmaps & shed non-LLM helpers.
    PaintingBinding.instance.imageCache.clear();
    PaintingBinding.instance.imageCache.clearLiveImages();
    unawaited(_resources.onMemoryPressure(MemoryPressureLevel.low));
  }

  Future<void> _runSync() async {
    final sync = widget.syncService;
    if (sync == null || _syncing) return;
    _syncing = true;
    try {
      // SQLite + HTTP only: never loads the on-device LLM weights.
      await sync.sync();
    } catch (_) {
      // Stay offline-first; failed sync leaves the durable outbox intact.
    } finally {
      _syncing = false;
      if (mounted) setState(() {});
    }
  }

  Future<bool> _requestLocalToolApproval(LocalToolApprovalRequest request) async {
    if (!mounted) return false;
    final argsText = const JsonEncoder.withIndent('  ').convert(request.args);
    final approved = await showDialog<bool>(
      context: context,
      barrierDismissible: false,
      builder: (ctx) => AlertDialog(
        title: const Text('Approve local tool call?'),
        content: SingleChildScrollView(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            mainAxisSize: MainAxisSize.min,
            children: [
              Text(
                '${request.toolName} (Tier ${request.riskTier})',
                style: const TextStyle(fontWeight: FontWeight.w700),
              ),
              const SizedBox(height: 6),
              Text(request.description),
              const SizedBox(height: 10),
              SelectableText(
                argsText,
                style: const TextStyle(fontFamily: 'monospace', fontSize: 12),
              ),
            ],
          ),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Reject')),
          FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Approve')),
        ],
      ),
    );
    return approved == true;
  }

  Future<void> _persistOfflineTurn({
    required String conversationId,
    required String prompt,
    required String? assistantContent,
    required String? userMessageId,
    required String? assistantMessageId,
  }) async {
    final sync = widget.syncService;
    if (sync == null) return;
    try {
      final existingConv = await sync.getLocal('conversation', conversationId);
      if (existingConv == null || isDeletedValue(existingConv['deleted'])) {
        await sync.saveLocalEntity(
          'conversation',
          {
            'id': conversationId,
            'title': _sessionTitle ??
                (prompt.length > 36 ? '${prompt.substring(0, 36)}…' : prompt),
            'active_model': 'android-local',
          },
          entityId: conversationId,
        );
      }
      final did = await sync.deviceId();
      if (userMessageId != null) {
        await sync.saveLocalEntity(
          'message',
          {
            'id': userMessageId,
            'conversation_id': conversationId,
            'role': 'user',
            'content': prompt,
            'created_at': nowIso(),
            'device_id': did,
          },
          entityId: userMessageId,
        );
      }
      if (assistantMessageId != null &&
          assistantContent != null &&
          assistantContent.trim().isNotEmpty) {
        await sync.saveLocalEntity(
          'message',
          {
            'id': assistantMessageId,
            'conversation_id': conversationId,
            'role': 'assistant',
            'content': assistantContent.trim(),
            'created_at': nowIso(),
            'device_id': did,
          },
          entityId: assistantMessageId,
        );
      }
    } catch (_) {
      // Local persistence failure must not break the offline answer.
    }
  }

  Future<void> _sendOffline(String prompt) async {
    final history = _items
        .where((item) => item['kind'] == 'message')
        .map((item) => {
              'role': '${item['role'] ?? 'user'}',
              'content': '${item['content'] ?? ''}',
            })
        .where((m) => (m['content'] ?? '').trim().isNotEmpty)
        .toList();

    final conversationId = _sessionId ?? newStableId('conv');
    final userMessageId = newStableId('msg');
    final assistantMessageId = newStableId('msg');
    _sessionId = conversationId;
    _sessionTitle ??= prompt.length > 36 ? '${prompt.substring(0, 36)}…' : prompt;
    _lastUserPrompt = prompt;

    setState(() {
      _streaming = true;
      _genStage = 'Offline local model…';
      _items.add({
        'kind': 'message',
        'id': userMessageId,
        'conversation_id': conversationId,
        'role': 'user',
        'content': prompt,
      });
      _items.add({
        'kind': 'message',
        'id': assistantMessageId,
        'conversation_id': conversationId,
        'role': 'assistant',
        'content': '',
      });
    });
    _scrollToBottom();

    final runner = _localRunner;
    if (runner == null || _activeLlm == null) {
      await _persistOfflineTurn(
        conversationId: conversationId,
        prompt: prompt,
        assistantContent: null,
        userMessageId: userMessageId,
        assistantMessageId: null,
      );
      if (mounted) {
        setState(() {
          _streaming = false;
          _genStage = '';
        });
      }
      return;
    }

    final resources = _resources;
    if (resources.isRegistered('llm')) {
      try {
        await resources.acquire('llm');
      } catch (_) {}
    }

    void finishTurn({String? error}) {
      _flushTokens();
      final assistantText = _items.isNotEmpty
          ? '${_items.last['content'] ?? ''}'
          : '';
      unawaited(
        _persistOfflineTurn(
          conversationId: conversationId,
          prompt: prompt,
          assistantContent: assistantText,
          userMessageId: userMessageId,
          assistantMessageId: assistantMessageId,
        ).whenComplete(() => _runSync()),
      );
      if (resources.isRegistered('llm')) resources.release('llm');
      if (mounted) {
        setState(() {
          _streaming = false;
          _genStage = error ?? '';
          if (error != null && _items.isNotEmpty) {
            _items.last['content'] =
                '${_items.last['content']}\n\n**$error**'.trim();
          }
        });
      }
      final finalText = assistantText.trim();
      if (_speakReplies && finalText.isNotEmpty) {
        unawaited(_voice.speak(finalText));
      }
    }

    _localAgentSub = runner
        .run(
          history: history,
          prompt: prompt,
          requestApproval: _requestLocalToolApproval,
        )
        .listen(
      (ev) {
        if (!mounted) return;
        if (ev.event == 'token') {
          if (ev.delta != null) _enqueueToken(ev.delta!);
          return;
        }
        _flushTokens();
        setState(() {
          if (ev.event == 'tool_start') {
            _genStage = 'Running ${ev.toolName}…';
            _items.insert(
              _items.length - 1,
              {
                'kind': 'tool',
                'tool_name': ev.toolName,
                'risk_tier': ev.riskTier,
                'args': ev.args,
              },
            );
          } else if (ev.event == 'tool_result') {
            final idx = _items.lastIndexWhere((e) => e['kind'] == 'tool');
            if (idx >= 0) {
              _items[idx]['output_preview'] =
                  jsonEncode(ev.result?['output'] ?? ev.result ?? const {});
              _items[idx]['ok'] = ev.ok;
            }
            _genStage = 'Thinking…';
          } else if (ev.event == 'error') {
            _genStage = 'Failed';
            if (_items.isNotEmpty) {
              _items.last['content'] =
                  '${_items.last['content']}\n\n**Error:** ${ev.error ?? 'Local model error'}';
            }
          } else if (ev.event == 'done') {
            final finished = ev.status == 'completed';
            _streaming = false;
            _genStage = finished ? '' : 'Stopped';
          }
        });
      },
      onDone: () => finishTurn(),
      onError: (Object err) => finishTurn(error: 'Offline error: $err'),
      cancelOnError: true,
    );
  }

  void _enqueueToken(String delta) {
    _tokenBuf.write(delta);
    _tokenFlushTimer ??= Timer(const Duration(milliseconds: 16), _flushTokens);
  }

  void _flushTokens() {
    _tokenFlushTimer?.cancel();
    _tokenFlushTimer = null;
    if (_tokenBuf.isEmpty || !mounted || _items.isEmpty) return;
    final chunk = _tokenBuf.toString();
    _tokenBuf.clear();
    final stick = _isNearBottom();
    setState(() {
      _genStage = 'Generating…';
      _items.last['content'] = '${_items.last['content']}$chunk';
    });
    if (stick) _scrollToBottom();
  }

  bool _isNearBottom() {
    if (!_scrollCtrl.hasClients) return true;
    final max = _scrollCtrl.position.maxScrollExtent;
    return (max - _scrollCtrl.position.pixels) < 140;
  }

  void _scrollToBottom() {
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (_scrollCtrl.hasClients) {
        _scrollCtrl.animateTo(
          _scrollCtrl.position.maxScrollExtent,
          duration: const Duration(milliseconds: 140),
          curve: Curves.easeOut,
        );
      }
    });
  }

  Future<void> _handleSharedFiles(List<SharedMediaFile> files) async {
    for (final f in files) {
      if (f.type == SharedMediaType.image) {
        final bytes = await File(f.path).readAsBytes();
        if (mounted) {
          setState(() => _pendingImagesB64.add(base64Encode(bytes)));
        }
      } else if (f.type == SharedMediaType.text || f.type == SharedMediaType.url) {
        _promptCtrl.text = '${_promptCtrl.text} ${f.path}'.trim();
      }
    }
  }

  Future<void> _pickAttachment() async {
    try {
      final res = await FilePicker.platform.pickFiles(type: FileType.image, withData: true);
      if (res == null || res.files.isEmpty) return;
      final file = res.files.first;
      final bytes = file.bytes ??
          (file.path != null ? await File(file.path!).readAsBytes() : null);
      if (bytes == null || !mounted) return;
      setState(() => _pendingImagesB64.add(base64Encode(bytes)));
      HapticFeedback.selectionClick();
    } catch (_) {
      // Ignore canceled/unsupported picker
    }
  }

  Future<void> _bootstrap() async {
    unawaited(_notificationCtrl.syncToken());
    if (widget.apiClient.apiToken.trim().isEmpty) {
      if (mounted) setState(() => _authValid = false);
      unawaited(_mobileVoice.syncWithHub());
      return;
    }
    try {
      await widget.apiClient.getTokenIdentity().timeout(const Duration(seconds: 4));
      final sessions = await widget.apiClient.listSessions().timeout(const Duration(seconds: 5));
      if (!mounted) return;
      setState(() {
        _authValid = true;
        _sessions
          ..clear()
          ..addAll(sessions);
      });
      if (sessions.isNotEmpty && _sessionId == null) {
        await _selectSession('${sessions.first['id']}');
      }
      unawaited(_mobileVoice.syncWithHub());
    } catch (e) {
      if (!mounted) return;
      if (e.toString().contains('401')) {
        setState(() => _authValid = false);
      }
    }
  }

  void _addApproval(Map<String, dynamic> data) {
    final id = '${data['approval_id'] ?? ''}';
    if (id.isEmpty || _resolvedApprovalIds.contains(id)) return;
    if (_approvals.any((a) => '${a['approval_id']}' == id)) return;
    setState(() => _approvals.add(data));
  }

  void _handleLocalNotificationTap(String? payload) {
    if (!mounted) return;
    unawaited(_openNotificationCenter());
  }

  Future<void> _openNotificationCenter() async {
    if (!mounted) return;
    await showNotificationCenter(
      context: context,
      controller: _notificationCtrl,
      onNavigate: _onNavigateNotification,
    );
  }

  Future<void> _onNavigateNotification(NotificationItem item) async {
    await _notificationCtrl.markRead(item);
    if (!mounted) return;
    final chatId = item.relatedChatId?.trim() ?? '';
    if (chatId.isNotEmpty && _sessions.any((s) => '${s['id']}' == chatId)) {
      await _selectSession(chatId);
      return;
    }
    if ((item.relatedTaskId?.trim() ?? '').isNotEmpty) {
      await Navigator.of(context).push(
        MaterialPageRoute(
          builder: (_) => JobsScreen(apiClient: widget.apiClient),
        ),
      );
      return;
    }
    setState(() => _tabIndex = 0);
  }

  Future<void> _decideApproval(
    Map<String, dynamic> ap,
    String decision, {
    String? rememberMode,
  }) async {
    final id = '${ap['approval_id'] ?? ''}';
    _resolvedApprovalIds.add(id);
    if (mounted) {
      setState(() {
        _approvals.removeWhere((a) => '${a['approval_id']}' == id);
      });
    }
    try {
      await widget.apiClient.decideApproval(
        approvalId: id,
        decision: decision,
        rememberMode: rememberMode,
      );
      if (mounted && rememberMode != null && rememberMode.isNotEmpty) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: Text(
              'Saved ${ap['tool_name']} → ${rememberMode.replaceAll('_', ' ')}',
            ),
            duration: const Duration(seconds: 2),
          ),
        );
      }
    } catch (e) {
      if (mounted) {
        final msg = e.toString();
        if (!msg.contains('404')) {
          ScaffoldMessenger.of(context).showSnackBar(
            SnackBar(content: Text('Approval $decision failed: $e')),
          );
        } else {
          ScaffoldMessenger.of(context).showSnackBar(
            const SnackBar(content: Text('Approval already resolved or expired.')),
          );
        }
      }
    }
  }

  Future<void> _selectSession(String sessionId) async {
    await _eventsSub?.cancel();
    final page = await widget.apiClient.fetchSessionHistory(sessionId, limit: 50, offset: 0);
    if (!mounted) return;
    final match = _sessions.where((s) => '${s['id']}' == sessionId);
    setState(() {
      _sessionId = sessionId;
      _sessionTitle = match.isNotEmpty ? '${match.first['title']}' : 'Conversation';
      _tabIndex = 0;
      _items
        ..clear()
        ..addAll(page.messages.map((m) => {'kind': 'message', ...m}))
        ..addAll(page.toolTraces.map((t) => {'kind': 'tool', ...t}));
      _approvals.clear();
    });
    _scrollToBottom();
    _eventsSub = widget.apiClient.subscribeSessionEvents(sessionId).listen(
      (ev) {
        if (!mounted) return;
        if (ev.event == 'approval_required') {
          final id = '${ev.data['approval_id'] ?? ''}';
          final wasNew = id.isNotEmpty &&
              !_resolvedApprovalIds.contains(id) &&
              !_approvals.any((a) => '${a['approval_id']}' == id);
          _addApproval(ev.data);
          if (wasNew) {
            _notifier.showApprovalAlert(
              approvalId: id,
              toolName: '${ev.data['tool_name']}',
              riskTier: (ev.data['risk_tier'] as num?)?.toInt() ?? 1,
            );
          }
        } else if (ev.event == 'done' && !_streaming) {
          _selectSession(sessionId);
        }
      },
      onError: (_) {},
    );
  }

  void _newChat() {
    _eventsSub?.cancel();
    if (_localAgentSub != null) {
      _localAgentSub?.cancel();
      _localAgentSub = null;
      if (_resources.isRegistered('llm')) _resources.release('llm');
    }
    HapticFeedback.selectionClick();
    setState(() {
      _tabIndex = 0;
      _sessionId = null;
      _sessionTitle = null;
      _genStage = '';
      _items.clear();
      _approvals.clear();
    });
  }

  void _send([String? overridePrompt]) {
    final prompt = (overridePrompt ?? _promptCtrl.text).trim();
    if (prompt.isEmpty || _streaming) return;
    _promptCtrl.clear();
    _lastUserPrompt = prompt;
    HapticFeedback.lightImpact();

    if (!_watcher.isOnline && _activeLlm != null) {
      unawaited(_sendOffline(prompt));
      return;
    }

    final images = List<String>.from(_pendingImagesB64);
    _pendingImagesB64.clear();

    setState(() {
      _streaming = true;
      _genStage = 'Thinking…';
      _sessionTitle ??= prompt.length > 36 ? '${prompt.substring(0, 36)}…' : prompt;
      _items.add({'kind': 'message', 'role': 'user', 'content': prompt});
      _items.add({'kind': 'message', 'role': 'assistant', 'content': ''});
    });
    _scrollToBottom();

    _chatSub = widget.apiClient
        .streamChat(
          prompt: prompt,
          sessionId: _sessionId,
          modelOverride: _modelOverride,
          images: images,
        )
        .listen(
      (ev) {
        if (!mounted) return;
        if (ev.event == 'token') {
          _enqueueToken('${ev.data['delta']}');
          return;
        }
        _flushTokens();
        setState(() {
          if (ev.event == 'status') {
            _sessionId = ev.data['session_id']?.toString();
            _taskRunId = ev.data['task_run_id']?.toString();
            final stage = '${ev.data['stage'] ?? ''}';
            if (stage == 'waiting_approval') {
              _genStage = 'Awaiting approval…';
            } else if (stage == 'calling_tool') {
              _genStage = 'Executing tool…';
            }
          } else if (ev.event == 'tool_start') {
            _genStage = 'Running ${ev.data['tool_name']}…';
            _items.insert(
              _items.length - 1,
              {
                'kind': 'tool',
                'tool_name': ev.data['tool_name'],
                'risk_tier': ev.data['risk_tier'],
                'args': ev.data['args'],
              },
            );
          } else if (ev.event == 'tool_result') {
            final idx = _items.lastIndexWhere((e) => e['kind'] == 'tool');
            if (idx >= 0) {
              _items[idx]['output_preview'] = ev.data['output_preview'];
              _items[idx]['ok'] = ev.data['ok'];
            }
            _genStage = 'Thinking…';
          } else if (ev.event == 'approval_required') {
            _addApproval(ev.data);
          } else if (ev.event == 'error') {
            _items.last['content'] =
                '${_items.last['content']}\n\n**Error:** ${ev.data['message']}';
            _genStage = 'Failed';
            _streaming = false;
          } else if (ev.event == 'done') {
            _streaming = false;
            _genStage = '';
            _taskRunId = null;
          }
        });
        if (ev.event == 'done') _bootstrap();
      },
      onDone: () {
        _flushTokens();
        if (mounted) {
          setState(() {
            _streaming = false;
            if (_genStage != 'Failed') _genStage = '';
          });
        }
      },
      onError: (err) {
        _flushTokens();
        if (mounted) {
          setState(() {
            _streaming = false;
            _genStage = 'Failed';
            if (_items.isNotEmpty && _items.last['role'] == 'assistant') {
              _items.last['content'] =
                  '${_items.last['content']}\n\nCould not reach Hub ($err).';
            }
          });
        }
      },
    );
  }

  Future<void> _openVoiceAssistant() async {
    if (_voiceOverlayOpen || !mounted) return;
    _voiceOverlayOpen = true;
    try {
      await VoiceAssistantScreen.open(
        context,
        apiClient: widget.apiClient,
        voiceController: _mobileVoice,
        voiceService: _voice,
        initialSessionId: _sessionId,
        onSessionChanged: (sid) {
          if (mounted) _sessionId = sid;
        },
        onTurnCompleted: () => unawaited(_bootstrap()),
      );
    } finally {
      _voiceOverlayOpen = false;
    }
  }

  void _toggleSpeakReplies() {
    HapticFeedback.selectionClick();
    setState(() => _speakReplies = !_speakReplies);
    if (!_speakReplies) unawaited(_voice.stopSpeaking());
  }

  Future<void> _queueForHub() async {
    final prompt = _promptCtrl.text.trim();
    if (prompt.isEmpty) return;
    _promptCtrl.clear();
    await _taskQueue.enqueue(prompt: prompt, sessionId: _sessionId);
    if (!mounted) return;
    setState(() {
      _items.add({'kind': 'message', 'role': 'user', 'content': '[Queued for Hub] $prompt'});
    });
  }

  Future<void> _stop() async {
    final runId = _taskRunId;
    _taskRunId = null;
    _tokenFlushTimer?.cancel();
    _tokenFlushTimer = null;
    _tokenBuf.clear();
    if (mounted) {
      setState(() {
        _streaming = false;
        _genStage = 'Stopped';
      });
    }
    final chatSub = _chatSub;
    _chatSub = null;
    final localSub = _localSub;
    _localSub = null;
    final agentSub = _localAgentSub;
    _localAgentSub = null;
    unawaited(chatSub?.cancel() ?? Future<void>.value());
    unawaited(localSub?.cancel() ?? Future<void>.value());
    unawaited(agentSub?.cancel() ?? Future<void>.value());
    if (agentSub != null && _resources.isRegistered('llm')) {
      _resources.release('llm');
    }
    if (runId != null && runId.isNotEmpty) {
      unawaited(
        widget.apiClient
            .cancelTask(runId)
            .timeout(const Duration(seconds: 3))
            .catchError((_) {}),
      );
    }
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _tokenFlushTimer?.cancel();
    _chatSub?.cancel();
    _eventsSub?.cancel();
    _localSub?.cancel();
    _localAgentSub?.cancel();
    _shareSub?.cancel();
    _watcher.removeListener(_onConnectivityChanged);
    _notificationCtrl.dispose();
    _profileCtrl.dispose();
    if (widget.connectivityWatcher == null) _watcher.dispose();
    if (widget.taskQueue == null) _taskQueue.close();
    _mobileVoice.dispose();
    if (widget.voiceService == null) unawaited(_voice.dispose());
    _promptCtrl.dispose();
    _scrollCtrl.dispose();
    super.dispose();
  }

  Widget _buildWelcomeState() {
    final online = _watcher.isOnline;
    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 6, 16, 12),
      children: [
        // Hero Greeting + Floating LiteAgent Robot Mascot (matches Screen 1!)
        Row(
          crossAxisAlignment: CrossAxisAlignment.center,
          children: [
            Expanded(
              child: ListenableBuilder(
                listenable: _profileCtrl,
                builder: (_, __) {
                  final rawName = _profileCtrl.profile.displayName.trim();
                  final firstName = rawName.isNotEmpty ? rawName.split(' ').first : '';
                  return Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        firstName.isNotEmpty ? 'Hello $firstName!' : 'Hello!',
                        style: const TextStyle(
                          fontSize: 24,
                          fontWeight: FontWeight.w800,
                          color: Colors.white,
                          letterSpacing: -0.4,
                        ),
                      ),
                      const SizedBox(height: 4),
                      Text(
                        online
                            ? 'How can I help you today?'
                            : 'Offline local mode ready',
                        style: TextStyle(
                          fontSize: 13.5,
                          color: Colors.white.withValues(alpha: 0.78),
                        ),
                      ),
                    ],
                  );
                },
              ),
            ),
            GestureDetector(
              onTap: _openVoiceAssistant,
              child: const Tooltip(
                message: 'Voice input',
                child: LiteAgentRobotLogo(
                  size: 86,
                  showHalo: true,
                  animate: false,
                  showRings: false,
                ),
              ),
            ),
          ],
        ),
        const SizedBox(height: 10),

        // Frosted White "Ask me anything..." bar with blue gradient Send circle
        Container(
          padding: const EdgeInsets.fromLTRB(14, 4, 6, 4),
          decoration: BoxDecoration(
            color: const Color(0xF2FFFFFF),
            borderRadius: BorderRadius.circular(999),
            boxShadow: const [
              BoxShadow(
                color: Color(0x300F172A),
                blurRadius: 18,
                offset: Offset(0, 6),
              ),
            ],
          ),
          child: Row(
            children: [
              const Icon(Icons.search_rounded, color: Color(0xFF475569), size: 20),
              const SizedBox(width: 8),
              Expanded(
                child: TextField(
                  controller: _promptCtrl,
                  style: const TextStyle(color: Color(0xFF0F172A), fontSize: 14.5),
                  textInputAction: TextInputAction.send,
                  decoration: InputDecoration(
                    hintText: online ? 'Ask me anything…' : 'Offline message…',
                    hintStyle: const TextStyle(color: Color(0xFF64748B)),
                    filled: false,
                    border: InputBorder.none,
                    enabledBorder: InputBorder.none,
                    focusedBorder: InputBorder.none,
                    contentPadding: const EdgeInsets.symmetric(vertical: 11),
                  ),
                  onSubmitted: (_) => _send(),
                ),
              ),
              _buildGradientCircleButton(
                icon: Icons.send_rounded,
                tooltip: 'Send message',
                size: 40,
                onTap: () => _promptCtrl.text.trim().isNotEmpty ? _send() : _openVoiceAssistant(),
              ),
            ],
          ),
        ),
        const SizedBox(height: 14),

        // 3 Frosted Lavender Quick Module Cards (Voice Assistant | History | Tools)
        Row(
          children: [
            _homeFeatureTile(
              icon: Icons.mic_rounded,
              label: 'Voice\nAssistant',
              color: const Color(0xFF4F46E5),
              onTap: _openVoiceAssistant,
            ),
            const SizedBox(width: 10),
            _homeFeatureTile(
              icon: Icons.history_rounded,
              label: 'Chat\nHistory',
              color: const Color(0xFF2563EB),
              onTap: () => setState(() => _tabIndex = 1),
            ),
            const SizedBox(width: 10),
            _homeFeatureTile(
              icon: Icons.build_rounded,
              label: 'Tools &\nControls',
              color: const Color(0xFF7C3AED),
              onTap: () => setState(() => _tabIndex = 2),
            ),
          ],
        ),
        const SizedBox(height: 16),

        // Quick Access row matching Screen 1
        Row(
          children: [
            const Text(
              'Quick Access',
              style: TextStyle(
                fontSize: 15,
                fontWeight: FontWeight.w700,
                color: Colors.white,
              ),
            ),
            const Spacer(),
            TextButton(
              onPressed: () => setState(() => _tabIndex = 2),
              child: const Text('See all >', style: TextStyle(color: Colors.white70, fontSize: 12.5)),
            ),
          ],
        ),
        const SizedBox(height: 4),
        Container(
          padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 14),
          decoration: BoxDecoration(
            gradient: LiteAgentTokens.lavenderCardGradient,
            borderRadius: BorderRadius.circular(22),
            boxShadow: const [
              BoxShadow(color: Color(0x260F172A), blurRadius: 16, offset: Offset(0, 6)),
            ],
          ),
          child: Row(
            mainAxisAlignment: MainAxisAlignment.spaceAround,
            children: [
              _quickAccessIcon(Icons.newspaper_rounded, 'News', const Color(0xFFEF4444), () => _send('Give me today\'s latest news headlines')),
              _quickAccessIcon(Icons.speed_rounded, 'Status', const Color(0xFFF59E0B), () => _send('Get my PC system status')),
              _quickAccessIcon(Icons.folder_rounded, 'Files', const Color(0xFF0EA5E9), () => _send('List files in my workspace')),
              _quickAccessIcon(Icons.summarize_rounded, 'Summary', const Color(0xFF6366F1), () => _send('Summarize my latest notes')),
            ],
          ),
        ),
        if (!_authValid) ...[
          const SizedBox(height: 16),
          Center(
            child: Container(
              decoration: BoxDecoration(
                gradient: LiteAgentTokens.orbGradient,
                borderRadius: BorderRadius.circular(999),
              ),
              child: TextButton.icon(
                onPressed: () => setState(() => _tabIndex = 3),
                icon: const Icon(Icons.key_outlined, color: Colors.white, size: 18),
                label: const Text(
                  'Connect / Generate Token',
                  style: TextStyle(color: Colors.white, fontWeight: FontWeight.w700),
                ),
              ),
            ),
          ),
        ],
      ],
    );
  }

  Widget _homeFeatureTile({
    required IconData icon,
    required String label,
    required Color color,
    required VoidCallback onTap,
  }) {
    return Expanded(
      child: Material(
        color: Colors.transparent,
        child: InkWell(
          borderRadius: BorderRadius.circular(20),
          onTap: onTap,
          child: Container(
            height: 108,
            padding: const EdgeInsets.all(10),
            decoration: BoxDecoration(
              gradient: LiteAgentTokens.lavenderCardGradient,
              borderRadius: BorderRadius.circular(20),
              boxShadow: const [
                BoxShadow(color: Color(0x280F172A), blurRadius: 14, offset: Offset(0, 5)),
              ],
            ),
            child: Column(
              mainAxisAlignment: MainAxisAlignment.center,
              children: [
                Icon(icon, size: 28, color: color),
                const SizedBox(height: 8),
                Text(
                  label,
                  textAlign: TextAlign.center,
                  style: const TextStyle(
                    fontSize: 12.2,
                    fontWeight: FontWeight.w700,
                    color: Color(0xFF1E293B),
                    height: 1.15,
                  ),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }

  Widget _quickAccessIcon(IconData icon, String label, Color color, VoidCallback onTap) {
    return InkWell(
      borderRadius: BorderRadius.circular(14),
      onTap: onTap,
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Container(
              width: 44,
              height: 44,
              decoration: BoxDecoration(
                shape: BoxShape.circle,
                color: color.withValues(alpha: 0.14),
              ),
              child: Icon(icon, color: color, size: 22),
            ),
            const SizedBox(height: 6),
            Text(
              label,
              style: const TextStyle(
                fontSize: 11.5,
                fontWeight: FontWeight.w600,
                color: Color(0xFF1E293B),
              ),
            ),
          ],
        ),
      ),
    );
  }

  String _formatMsgTime(dynamic raw) {
    final s = '$raw'.trim();
    if (s.isEmpty) return '';
    final dt = DateTime.tryParse(s)?.toLocal();
    if (dt == null) return '';
    final h12 = dt.hour % 12 == 0 ? 12 : dt.hour % 12;
    final m = dt.minute.toString().padLeft(2, '0');
    final mer = dt.hour >= 12 ? 'PM' : 'AM';
    return '$h12:$m $mer';
  }

  Widget _buildMessageTile(Map<String, dynamic> item, int idx) {
    final theme = Theme.of(context);
    final isDark = theme.brightness == Brightness.dark;
    if (item['kind'] == 'tool') {
      final tier = (item['risk_tier'] as num?)?.toInt() ?? 1;
      return Padding(
        padding: const EdgeInsets.symmetric(vertical: 4, horizontal: 30),
        child: Container(
          decoration: BoxDecoration(
            color: isDark
                ? const Color(0xFF101829).withValues(alpha: 0.85)
                : Colors.white.withValues(alpha: 0.9),
            borderRadius: BorderRadius.circular(14),
            border: Border.all(
              color: isDark
                  ? Colors.white.withValues(alpha: 0.10)
                  : Colors.black.withValues(alpha: 0.08),
            ),
          ),
          child: ExpansionTile(
            shape: const Border(),
            collapsedShape: const Border(),
            tilePadding: const EdgeInsets.symmetric(horizontal: 12, vertical: 0),
            leading: const Icon(Icons.build_outlined, size: 15),
            title: Row(
              children: [
                Expanded(
                  child: Text(
                    '${item['tool_name']}',
                    style: const TextStyle(fontFamily: 'monospace', fontSize: 12.5),
                    overflow: TextOverflow.ellipsis,
                  ),
                ),
                const SizedBox(width: 6),
                RiskTierBadge(tier: tier),
              ],
            ),
            children: [
              Padding(
                padding: const EdgeInsets.fromLTRB(12, 0, 12, 12),
                child: Align(
                  alignment: Alignment.centerLeft,
                  child: SelectableText(
                    '${item['output_preview'] ?? item['args'] ?? ''}',
                    style: const TextStyle(fontFamily: 'monospace', fontSize: 11.5),
                  ),
                ),
              ),
            ],
          ),
        ),
      );
    }

    final isUser = item['role'] == 'user';
    final content = '${item['content'] ?? ''}';
    final timestamp = _formatMsgTime(item['created_at']);
    if (isUser) {
      return Padding(
        padding: const EdgeInsets.only(top: 12, bottom: 4, left: 48),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.end,
          children: [
            Row(
              mainAxisAlignment: MainAxisAlignment.end,
              crossAxisAlignment: CrossAxisAlignment.end,
              children: [
                Flexible(
                  child: Container(
                    padding: const EdgeInsets.symmetric(horizontal: 15, vertical: 11),
                    constraints: const BoxConstraints(maxWidth: 640),
                    decoration: BoxDecoration(
                      gradient: const LinearGradient(
                        begin: Alignment.topLeft,
                        end: Alignment.bottomRight,
                        colors: [Color(0xFF6366F1), Color(0xFF4F46E5)],
                      ),
                      borderRadius: const BorderRadius.only(
                        topLeft: Radius.circular(18),
                        topRight: Radius.circular(18),
                        bottomLeft: Radius.circular(18),
                        bottomRight: Radius.circular(6),
                      ),
                      boxShadow: [
                        BoxShadow(
                          color: const Color(0xFF4F46E5).withValues(alpha: 0.32),
                          blurRadius: 12,
                          offset: const Offset(0, 4),
                        ),
                      ],
                    ),
                    child: LinkifiedSelectableText(
                      text: content,
                      style: const TextStyle(
                        color: Colors.white,
                        fontSize: 14.5,
                        height: 1.42,
                      ),
                      linkColor: const Color(0xFFBAE6FD),
                    ),
                  ),
                ),
                const SizedBox(width: 6),
                Container(
                  width: 24,
                  height: 24,
                  decoration: const BoxDecoration(
                    shape: BoxShape.circle,
                    gradient: LiteAgentTokens.orbGradient,
                  ),
                  child: const Icon(Icons.person_rounded, color: Colors.white, size: 14),
                ),
              ],
            ),
            if (timestamp.isNotEmpty)
              Padding(
                padding: const EdgeInsets.only(top: 4, right: 16),
                child: Text(
                  timestamp,
                  style: TextStyle(
                    fontSize: 10.5,
                    color: isDark
                        ? Colors.white.withValues(alpha: 0.42)
                        : const Color(0xFF64748B),
                  ),
                ),
              ),
          ],
        ),
      );
    }

    final isLast = idx == _items.length - 1;
    return Padding(
      padding: const EdgeInsets.only(top: 10, bottom: 8, right: 24),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const Padding(
            padding: EdgeInsets.only(top: 4, right: 8),
            child: LiteAgentRobotLogo(size: 30, showHalo: true, animate: false),
          ),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Container(
                  padding: const EdgeInsets.symmetric(horizontal: 15, vertical: 12),
                  decoration: BoxDecoration(
                    gradient: LiteAgentTokens.lavenderCardGradient,
                    borderRadius: const BorderRadius.only(
                      topLeft: Radius.circular(6),
                      topRight: Radius.circular(18),
                      bottomLeft: Radius.circular(18),
                      bottomRight: Radius.circular(18),
                    ),
                    border: Border.all(
                      color: const Color(0x99A5B4FC),
                    ),
                    boxShadow: const [
                      BoxShadow(
                        color: Color(0x220F172A),
                        blurRadius: 12,
                        offset: Offset(0, 4),
                      ),
                    ],
                  ),
                  child: content.isNotEmpty
                      ? Theme(
                          data: ThemeData.light(useMaterial3: true),
                          child: RichMessageView(text: content),
                        )
                      : Text(
                          _genStage.isEmpty ? 'Thinking…' : _genStage,
                          style: const TextStyle(
                            color: Color(0xFF475569),
                            fontSize: 14,
                          ),
                        ),
                ),
                if (content.isNotEmpty && (!isLast || !_streaming))
                  Padding(
                    padding: const EdgeInsets.only(top: 4, left: 2),
                    child: Row(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        IconButton(
                          tooltip: 'Copy response',
                          visualDensity: VisualDensity.compact,
                          constraints: const BoxConstraints(minWidth: 34, minHeight: 34),
                          icon: Icon(
                            Icons.copy_rounded,
                            size: 16,
                            color: isDark ? Colors.white60 : const Color(0xFF64748B),
                          ),
                          onPressed: () {
                            Clipboard.setData(ClipboardData(text: content));
                            HapticFeedback.selectionClick();
                            ScaffoldMessenger.of(context).showSnackBar(
                              const SnackBar(
                                content: Text('Response copied'),
                                duration: Duration(seconds: 1),
                              ),
                            );
                          },
                        ),
                        if (isLast && _lastUserPrompt != null)
                          IconButton(
                            tooltip: 'Regenerate response',
                            visualDensity: VisualDensity.compact,
                            constraints: const BoxConstraints(minWidth: 34, minHeight: 34),
                            icon: Icon(
                              Icons.refresh_rounded,
                              size: 17,
                              color: isDark ? Colors.white60 : const Color(0xFF64748B),
                            ),
                            onPressed: () => _send(_lastUserPrompt),
                          ),
                        IconButton(
                          tooltip: 'Share response',
                          visualDensity: VisualDensity.compact,
                          constraints: const BoxConstraints(minWidth: 34, minHeight: 34),
                          icon: Icon(
                            Icons.share_outlined,
                            size: 16,
                            color: isDark ? Colors.white60 : const Color(0xFF64748B),
                          ),
                          onPressed: () => MobileDeviceBridge.shareText(content),
                        ),
                      ],
                    ),
                  ),
              ],
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildGradientCircleButton({
    required IconData icon,
    required String tooltip,
    required VoidCallback? onTap,
    bool danger = false,
    double size = 44,
  }) {
    return Tooltip(
      message: tooltip,
      child: Material(
        color: Colors.transparent,
        child: InkWell(
          customBorder: const CircleBorder(),
          onTap: onTap,
          child: Container(
            width: size,
            height: size,
            decoration: BoxDecoration(
              shape: BoxShape.circle,
              color: danger ? LiteAgentTokens.danger : null,
              gradient: danger ? null : LiteAgentTokens.orbGradient,
              boxShadow: [
                BoxShadow(
                  color: (danger ? LiteAgentTokens.danger : LiteAgentTokens.accent)
                      .withValues(alpha: 0.44),
                  blurRadius: 16,
                  offset: const Offset(0, 3),
                ),
              ],
            ),
            child: Icon(icon, color: Colors.white, size: size * 0.48),
          ),
        ),
      ),
    );
  }

  Widget _buildTopBar(bool isWelcome, bool online) {
    final isDark = Theme.of(context).brightness == Brightness.dark;
    return Padding(
      padding: const EdgeInsets.fromLTRB(16, 10, 16, 6),
      child: isWelcome
          ? Row(
              children: [
                ListenableBuilder(
                  listenable: _profileCtrl,
                  builder: (ctx, _) {
                    final p = _profileCtrl.profile;
                    return InkWell(
                      borderRadius: BorderRadius.circular(999),
                      onTap: p.shouldDisplay
                          ? () => showDeveloperProfileSheet(ctx, controller: _profileCtrl)
                          : null,
                      child: Row(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          if (p.shouldDisplay)
                            DeveloperProfileAvatar(
                              profile: p,
                              apiClient: widget.apiClient,
                              size: 40,
                            )
                          else
                            const LiteAgentGlassOrb(size: 38, animate: false),
                          const SizedBox(width: 11),
                          Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            mainAxisSize: MainAxisSize.min,
                            children: [
                              Text(
                                'Welcome Back!',
                                style: TextStyle(
                                  fontSize: 11.5,
                                  color: isDark
                                      ? Colors.white.withValues(alpha: 0.62)
                                      : const Color(0xFF64748B),
                                ),
                              ),
                              Text(
                                p.displayName.isNotEmpty ? p.displayName : 'Lite Agent',
                                style: TextStyle(
                                  fontSize: 15,
                                  fontWeight: FontWeight.w600,
                                  color: isDark ? Colors.white : const Color(0xFF0F172A),
                                ),
                              ),
                            ],
                          ),
                        ],
                      ),
                    );
                  },
                ),
                const Spacer(),
                GlassCircleButton(
                  icon: _speakReplies ? Icons.volume_up_rounded : Icons.volume_off_outlined,
                  tooltip: _speakReplies ? 'Speak replies on' : 'Speak replies',
                  onTap: _toggleSpeakReplies,
                  size: 38,
                ),
                const SizedBox(width: 6),
                ListenableBuilder(
                  listenable: _notificationCtrl,
                  builder: (ctx, _) {
                    final count = _notificationCtrl.unreadCount;
                    return GlassCircleButton(
                      icon: Icons.notifications_none_rounded,
                      tooltip: count > 0 ? '$count unread notifications' : 'Notifications',
                      onTap: _openNotificationCenter,
                      size: 38,
                      child: Badge.count(
                        count: count,
                        maxCount: 99,
                        isLabelVisible: count > 0,
                        child: Icon(
                          Icons.notifications_none_rounded,
                          size: 19,
                          color: isDark ? Colors.white : const Color(0xFF0F172A),
                        ),
                      ),
                    );
                  },
                ),
                const SizedBox(width: 8),
                InkWell(
                  borderRadius: BorderRadius.circular(999),
                  onTap: _openVoiceAssistant,
                  child: Container(
                    padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
                    decoration: BoxDecoration(
                      gradient: LiteAgentTokens.orbGradient,
                      borderRadius: BorderRadius.circular(999),
                      boxShadow: [
                        BoxShadow(
                          color: LiteAgentTokens.accent.withValues(alpha: 0.36),
                          blurRadius: 14,
                          offset: const Offset(0, 3),
                        ),
                      ],
                    ),
                    child: Row(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        Icon(
                          Icons.auto_awesome_rounded,
                          size: 15,
                          color: online ? Colors.white : Colors.white70,
                        ),
                        const SizedBox(width: 5),
                        Text(
                          online ? 'Hey Lite' : 'Offline',
                          style: const TextStyle(
                            color: Colors.white,
                            fontWeight: FontWeight.w600,
                            fontSize: 12.5,
                          ),
                        ),
                      ],
                    ),
                  ),
                ),
              ],
            )
          : Row(
              children: [
                GlassCircleButton(
                  icon: Icons.chevron_left_rounded,
                  tooltip: 'New chat',
                  onTap: _newChat,
                ),
                Expanded(
                  child: Column(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Text(
                        _sessionTitle ?? 'Chat with AI',
                        textAlign: TextAlign.center,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: TextStyle(
                          fontSize: 15,
                          fontWeight: FontWeight.w600,
                          color: isDark ? Colors.white : const Color(0xFF0F172A),
                        ),
                      ),
                      const SizedBox(height: 2),
                      _buildModelChip(isDark),
                    ],
                  ),
                ),
                PopupMenuButton<String>(
                  tooltip: 'More options',
                  onSelected: (val) {
                    switch (val) {
                      case 'new':
                        _newChat();
                      case 'model':
                        unawaited(_openModelPicker());
                      case 'voice':
                        unawaited(_openVoiceAssistant());
                      case 'speak':
                        _toggleSpeakReplies();
                      case 'sync':
                        unawaited(_runSync());
                      case 'notifs':
                        unawaited(_openNotificationCenter());
                      case 'profile':
                        showDeveloperProfileSheet(context, controller: _profileCtrl);
                    }
                  },
                  itemBuilder: (_) => [
                    const PopupMenuItem(value: 'new', child: Text('New chat')),
                    const PopupMenuItem(value: 'model', child: Text('Switch model')),
                    const PopupMenuItem(value: 'voice', child: Text('Hey Lite Voice')),
                    PopupMenuItem(
                      value: 'speak',
                      child: Text(_speakReplies ? 'Mute spoken replies' : 'Speak replies'),
                    ),
                    if (widget.syncService != null)
                      const PopupMenuItem(value: 'sync', child: Text('Sync now')),
                    const PopupMenuItem(value: 'notifs', child: Text('Notifications')),
                    if (_profileCtrl.profile.shouldDisplay)
                      const PopupMenuItem(value: 'profile', child: Text('Developer Profile')),
                  ],
                  child: const IgnorePointer(
                    child: GlassCircleButton(
                      icon: Icons.more_horiz_rounded,
                      tooltip: 'More options',
                      onTap: null,
                    ),
                  ),
                ),
              ],
            ),
    );
  }

  String get _activeModelLabel {
    final raw = _modelOverride ?? _defaultModel;
    if (raw == null || raw.isEmpty) return 'Model';
    return raw.contains('::') ? raw.split('::').last : raw;
  }

  Future<void> _openModelPicker() async {
    final isDark = Theme.of(context).brightness == Brightness.dark;
    Map<String, dynamic>? payload;
    String? error;
    try {
      payload = await widget.apiClient.listModels();
      final def = payload['default_model']?.toString();
      if (mounted && def != null && def.isNotEmpty) {
        setState(() => _defaultModel = def);
      }
    } catch (e) {
      error = e.toString();
    }
    if (!mounted) return;
    final defaultModel = payload?['default_model']?.toString() ?? _defaultModel ?? '';
    final rawList = (payload?['models'] as List<dynamic>? ?? const [])
        .whereType<Map>()
        .map((m) => Map<String, dynamic>.from(m))
        .where((m) => m['selectable'] != false)
        .toList();

    await showModalBottomSheet<void>(
      context: context,
      backgroundColor: isDark ? const Color(0xFF0E1525) : Colors.white,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(24)),
      ),
      builder: (ctx) {
        final activeId = _modelOverride ?? defaultModel;
        return SafeArea(
          child: Padding(
            padding: const EdgeInsets.fromLTRB(16, 12, 16, 16),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Center(
                  child: Container(
                    width: 38,
                    height: 4,
                    decoration: BoxDecoration(
                      color: isDark ? Colors.white24 : Colors.black12,
                      borderRadius: BorderRadius.circular(999),
                    ),
                  ),
                ),
                const SizedBox(height: 14),
                Row(
                  children: [
                    Text(
                      'Switch Model',
                      style: TextStyle(
                        fontSize: 16.5,
                        fontWeight: FontWeight.w700,
                        color: isDark ? Colors.white : const Color(0xFF0F172A),
                      ),
                    ),
                    const Spacer(),
                    if (payload != null)
                      Text(
                        payload['provider_reachable'] == true ? 'Online' : 'Offline',
                        style: TextStyle(
                          fontSize: 12,
                          fontWeight: FontWeight.w600,
                          color: payload['provider_reachable'] == true
                              ? const Color(0xFF10B981)
                              : const Color(0xFFF59E0B),
                        ),
                      ),
                  ],
                ),
                const SizedBox(height: 10),
                if (error != null)
                  Padding(
                    padding: const EdgeInsets.symmetric(vertical: 16),
                    child: Text(
                      'Could not load models: $error',
                      style: const TextStyle(fontSize: 13, color: Color(0xFFEF4444)),
                    ),
                  )
                else if (rawList.isEmpty)
                  Padding(
                    padding: const EdgeInsets.symmetric(vertical: 16),
                    child: Text(
                      'No selectable models returned by Hub.',
                      style: TextStyle(
                        fontSize: 13,
                        color: isDark ? Colors.white60 : Colors.black54,
                      ),
                    ),
                  )
                else
                  Flexible(
                    child: ListView.separated(
                      shrinkWrap: true,
                      itemCount: rawList.length,
                      separatorBuilder: (_, __) => const SizedBox(height: 6),
                      itemBuilder: (_, idx) {
                        final m = rawList[idx];
                        final id = m['id']?.toString() ?? '';
                        final name = m['name']?.toString() ?? id;
                        final provider = m['provider']?.toString() ?? 'local';
                        final available = m['available'] == true;
                        final isDefault = m['is_default'] == true;
                        final selected = id == activeId;
                        return Material(
                          color: selected
                              ? LiteAgentTokens.accent.withValues(alpha: isDark ? 0.22 : 0.12)
                              : (isDark
                                  ? Colors.white.withValues(alpha: 0.04)
                                  : const Color(0xFFF8FAFC)),
                          borderRadius: BorderRadius.circular(14),
                          child: InkWell(
                            borderRadius: BorderRadius.circular(14),
                            onTap: () {
                              setState(() {
                                _modelOverride = id == defaultModel ? null : id;
                              });
                              Navigator.of(ctx).pop();
                              ScaffoldMessenger.of(context).showSnackBar(
                                SnackBar(
                                  content: Text('Model switched to $name ($provider)'),
                                  duration: const Duration(seconds: 2),
                                ),
                              );
                            },
                            child: Padding(
                              padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 11),
                              child: Row(
                                children: [
                                  Container(
                                    width: 8,
                                    height: 8,
                                    decoration: BoxDecoration(
                                      shape: BoxShape.circle,
                                      color: available
                                          ? const Color(0xFF10B981)
                                          : const Color(0xFFF59E0B),
                                    ),
                                  ),
                                  const SizedBox(width: 10),
                                  Expanded(
                                    child: Column(
                                      crossAxisAlignment: CrossAxisAlignment.start,
                                      children: [
                                        Text(
                                          name,
                                          maxLines: 1,
                                          overflow: TextOverflow.ellipsis,
                                          style: TextStyle(
                                            fontSize: 13.5,
                                            fontWeight: FontWeight.w600,
                                            color: isDark ? Colors.white : const Color(0xFF0F172A),
                                          ),
                                        ),
                                        Text(
                                          isDefault ? '$provider · Default' : provider,
                                          style: TextStyle(
                                            fontSize: 11.5,
                                            color: isDark ? Colors.white60 : Colors.black54,
                                          ),
                                        ),
                                      ],
                                    ),
                                  ),
                                  if (selected)
                                    const Icon(
                                      Icons.check_rounded,
                                      size: 19,
                                      color: LiteAgentTokens.accent,
                                    ),
                                ],
                              ),
                            ),
                          ),
                        );
                      },
                    ),
                  ),
              ],
            ),
          ),
        );
      },
    );
  }

  Widget _buildModelChip(bool isDark) {
    return InkWell(
      borderRadius: BorderRadius.circular(999),
      onTap: _openModelPicker,
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
        decoration: BoxDecoration(
          color: isDark ? Colors.white.withValues(alpha: 0.08) : const Color(0xFFEEF2FF),
          borderRadius: BorderRadius.circular(999),
          border: Border.all(
            color: isDark
                ? Colors.white.withValues(alpha: 0.14)
                : LiteAgentTokens.accent.withValues(alpha: 0.25),
          ),
        ),
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            const Icon(Icons.auto_awesome_rounded, size: 12.5, color: LiteAgentTokens.accent),
            const SizedBox(width: 4),
            ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 120),
              child: Text(
                _activeModelLabel,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(
                  fontSize: 11.5,
                  fontWeight: FontWeight.w600,
                  color: isDark ? Colors.white.withValues(alpha: 0.90) : const Color(0xFF1E293B),
                ),
              ),
            ),
            const SizedBox(width: 2),
            Icon(
              Icons.keyboard_arrow_down_rounded,
              size: 15,
              color: isDark ? Colors.white70 : const Color(0xFF475569),
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildComposerDock(bool isWelcome, bool online) {
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final glassFill = isDark
        ? const Color(0xFF0E1525).withValues(alpha: 0.88)
        : Colors.white.withValues(alpha: 0.94);
    final borderCol = isDark
        ? Colors.white.withValues(alpha: 0.13)
        : Colors.black.withValues(alpha: 0.09);

    if (isWelcome) {
      return SafeArea(
        top: false,
        child: Padding(
          padding: const EdgeInsets.fromLTRB(12, 2, 12, 10),
          child: Container(
            padding: const EdgeInsets.fromLTRB(10, 10, 10, 10),
            decoration: BoxDecoration(
              color: glassFill,
              borderRadius: BorderRadius.circular(24),
              border: Border.all(color: borderCol),
            ),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                Row(
                  children: [
                    GlassCircleButton(
                      icon: Icons.graphic_eq_rounded,
                      tooltip: 'Voice input',
                      onTap: _openVoiceAssistant,
                      size: 40,
                    ),
                    const SizedBox(width: 8),
                    Expanded(
                      child: ValueListenableBuilder<TextEditingValue>(
                        valueListenable: _promptCtrl,
                        builder: (_, val, __) => TextField(
                          controller: _promptCtrl,
                          minLines: 1,
                          maxLines: 4,
                          textInputAction: TextInputAction.send,
                          style: const TextStyle(fontSize: 14.5),
                          decoration: InputDecoration(
                            hintText: online ? 'Ask me anything…' : 'Offline message…',
                            filled: true,
                            fillColor: isDark
                                ? Colors.white.withValues(alpha: 0.055)
                                : const Color(0xFFF1F5F9),
                            contentPadding: const EdgeInsets.symmetric(
                              horizontal: 14,
                              vertical: 10,
                            ),
                            border: OutlineInputBorder(
                              borderRadius: BorderRadius.circular(999),
                              borderSide: BorderSide.none,
                            ),
                            enabledBorder: OutlineInputBorder(
                              borderRadius: BorderRadius.circular(999),
                              borderSide: BorderSide.none,
                            ),
                            focusedBorder: OutlineInputBorder(
                              borderRadius: BorderRadius.circular(999),
                              borderSide: BorderSide(
                                color: LiteAgentTokens.accent.withValues(alpha: 0.55),
                              ),
                            ),
                            suffixIcon: IconButton(
                              tooltip: 'Attach image',
                              icon: const Icon(Icons.attach_file_rounded, size: 19),
                              onPressed: _streaming ? null : _pickAttachment,
                            ),
                          ),
                          onSubmitted: (_) => _send(),
                        ),
                      ),
                    ),
                    const SizedBox(width: 8),
                    _streaming
                        ? _buildGradientCircleButton(
                            icon: Icons.stop_rounded,
                            tooltip: 'Stop generation',
                            danger: true,
                            size: 40,
                            onTap: _stop,
                          )
                        : ValueListenableBuilder<TextEditingValue>(
                            valueListenable: _promptCtrl,
                            builder: (_, val, __) => _buildGradientCircleButton(
                              icon: Icons.send_rounded,
                              tooltip: 'Send message',
                              size: 40,
                              onTap: val.text.trim().isNotEmpty ? () => _send() : _openVoiceAssistant,
                            ),
                          ),
                  ],
                ),
                const SizedBox(height: 6),
                Align(
                  alignment: Alignment.centerLeft,
                  child: _buildModelChip(isDark),
                ),
                if (_showTopics) ...[
                  const SizedBox(height: 10),
                  SizedBox(
                    height: 34,
                    child: ListView.separated(
                      scrollDirection: Axis.horizontal,
                      itemCount: _shortcuts.length,
                      separatorBuilder: (_, __) => const SizedBox(width: 8),
                      itemBuilder: (_, idx) {
                        final (label, prompt) = _shortcuts[idx];
                        return Material(
                          color: isDark
                              ? Colors.white.withValues(alpha: 0.055)
                              : const Color(0xFFF1F5F9),
                          borderRadius: BorderRadius.circular(999),
                          child: InkWell(
                            borderRadius: BorderRadius.circular(999),
                            onTap: () => _send(prompt),
                            child: Container(
                              padding: const EdgeInsets.symmetric(horizontal: 13),
                              decoration: BoxDecoration(
                                borderRadius: BorderRadius.circular(999),
                                border: Border.all(color: borderCol),
                              ),
                              alignment: Alignment.center,
                              child: Text(
                                '$label +',
                                style: TextStyle(
                                  fontSize: 12,
                                  fontWeight: FontWeight.w500,
                                  color: isDark
                                      ? Colors.white.withValues(alpha: 0.80)
                                      : const Color(0xFF334155),
                                ),
                              ),
                            ),
                          ),
                        );
                      },
                    ),
                  ),
                ],
              ],
            ),
          ),
        ),
      );
    }

    // Active chat sleek single-pill composer (matches mockup screen #3!)
    return SafeArea(
      top: false,
      child: Padding(
        padding: const EdgeInsets.fromLTRB(12, 6, 12, 10),
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.end,
          children: [
            Expanded(
              child: Container(
                padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
                decoration: BoxDecoration(
                  color: glassFill,
                  borderRadius: BorderRadius.circular(28),
                  border: Border.all(color: borderCol),
                ),
                child: Row(
                  crossAxisAlignment: CrossAxisAlignment.end,
                  children: [
                    IconButton(
                      tooltip: 'Attach image',
                      icon: const Icon(Icons.attach_file_rounded, size: 20),
                      onPressed: _streaming ? null : _pickAttachment,
                    ),
                    Expanded(
                      child: ValueListenableBuilder<TextEditingValue>(
                        valueListenable: _promptCtrl,
                        builder: (_, val, __) => TextField(
                          controller: _promptCtrl,
                          minLines: 1,
                          maxLines: 5,
                          textInputAction: TextInputAction.send,
                          style: const TextStyle(fontSize: 14.5),
                          decoration: InputDecoration(
                            hintText: online ? 'Type message…' : 'Offline message…',
                            filled: false,
                            border: InputBorder.none,
                            enabledBorder: InputBorder.none,
                            focusedBorder: InputBorder.none,
                            contentPadding: const EdgeInsets.symmetric(vertical: 12),
                            suffixIcon: !online && val.text.trim().isNotEmpty
                                ? IconButton(
                                    tooltip: 'Queue for Hub',
                                    icon: const Icon(Icons.schedule_send_outlined, size: 19),
                                    onPressed: _queueForHub,
                                  )
                                : null,
                          ),
                          onSubmitted: (_) => _send(),
                        ),
                      ),
                    ),
                  ],
                ),
              ),
            ),
            const SizedBox(width: 8),
            _streaming
                ? _buildGradientCircleButton(
                    icon: Icons.stop_rounded,
                    tooltip: 'Stop generation',
                    danger: true,
                    size: 48,
                    onTap: _stop,
                  )
                : ValueListenableBuilder<TextEditingValue>(
                    valueListenable: _promptCtrl,
                    builder: (_, val, __) {
                      final hasText = val.text.trim().isNotEmpty;
                      return _buildGradientCircleButton(
                        icon: hasText ? Icons.arrow_upward_rounded : Icons.graphic_eq_rounded,
                        tooltip: hasText ? 'Send message' : 'Hey Lite Voice Assistant',
                        size: 48,
                        onTap: hasText ? () => _send() : _openVoiceAssistant,
                      );
                    },
                  ),
          ],
        ),
      ),
    );
  }

  Widget _buildChatTab() {
    final online = _watcher.isOnline;
    final theme = Theme.of(context);
    final isWelcome = _items.isEmpty;
    return Scaffold(
      backgroundColor: Colors.transparent,
      body: LiteAgentAtmosphericBackdrop(
        glowCenter: isWelcome ? const Alignment(0, -0.30) : const Alignment(0.25, -0.85),
        child: SafeArea(
          bottom: false,
          child: GestureDetector(
            onTap: () => FocusScope.of(context).unfocus(),
            child: Center(
              child: ConstrainedBox(
                constraints: const BoxConstraints(maxWidth: 820),
                child: Column(
                  children: [
                    _buildTopBar(isWelcome, online),
                    Expanded(
                      child: isWelcome
                          ? _buildWelcomeState()
                          : ListView.builder(
                              controller: _scrollCtrl,
                              keyboardDismissBehavior: ScrollViewKeyboardDismissBehavior.onDrag,
                              cacheExtent: 320,
                              addAutomaticKeepAlives: false,
                              padding: const EdgeInsets.symmetric(
                                horizontal: LiteAgentTokens.lg,
                                vertical: LiteAgentTokens.sm,
                              ),
                              itemCount: _items.length,
                              itemBuilder: (_, idx) => RepaintBoundary(
                                child: _buildMessageTile(_items[idx], idx),
                              ),
                            ),
                    ),
                    for (final ap in _approvals)
                      Padding(
                        key: ValueKey('ap_${ap['approval_id']}'),
                        padding: const EdgeInsets.symmetric(
                          horizontal: LiteAgentTokens.md,
                          vertical: 4,
                        ),
                        child: ApprovalCard(
                          approval: ap,
                          onDecide: (decision, _, {rememberMode}) =>
                              _decideApproval(ap, decision, rememberMode: rememberMode),
                        ),
                      ),
                    if (_genStage.isNotEmpty)
                      Padding(
                        padding: const EdgeInsets.only(bottom: 4),
                        child: GenerationStatusPill(
                          label: _genStage,
                          icon: _genStage == 'Failed'
                              ? Icons.error_outline
                              : (_genStage.contains('approval')
                                  ? Icons.shield_outlined
                                  : Icons.auto_awesome),
                          color: _genStage == 'Failed'
                              ? LiteAgentTokens.danger
                              : (_genStage.contains('approval') ? LiteAgentTokens.warning : null),
                        ),
                      ),
                    if (_pendingImagesB64.isNotEmpty)
                      Padding(
                        padding: const EdgeInsets.symmetric(
                          horizontal: LiteAgentTokens.lg,
                          vertical: 4,
                        ),
                        child: Align(
                          alignment: Alignment.centerLeft,
                          child: InputChip(
                            avatar: const Icon(Icons.image_outlined, size: 16),
                            label: Text('${_pendingImagesB64.length} image(s) attached'),
                            onDeleted: () => setState(() => _pendingImagesB64.clear()),
                          ),
                        ),
                      ),
                    ListenableBuilder(
                      listenable: _mobileVoice,
                      builder: (_, __) {
                        final vState = _mobileVoice.state;
                        final wwActive = _mobileVoice.wakeWordActive;
                        if (!wwActive && vState == VoiceState.idle) {
                          return const SizedBox.shrink();
                        }
                        final (label, dotColor, showCancel) = switch (vState) {
                          VoiceState.listening => (
                              _mobileVoice.statusMessage.isNotEmpty
                                  ? _mobileVoice.statusMessage
                                  : 'Listening…',
                              LiteAgentTokens.danger,
                              true,
                            ),
                          VoiceState.processing => (
                              _mobileVoice.statusMessage.isNotEmpty
                                  ? _mobileVoice.statusMessage
                                  : 'Transcribing…',
                              theme.colorScheme.primary,
                              false,
                            ),
                          VoiceState.error => (
                              _mobileVoice.statusMessage.isNotEmpty
                                  ? _mobileVoice.statusMessage
                                  : 'Voice error',
                              LiteAgentTokens.danger,
                              false,
                            ),
                          _ => (
                              _mobileVoice.isBackgroundActive
                                  ? 'Hey Lite active (even when closed)'
                                  : 'Wake word active: "${_mobileVoice.settings.wakePhrase}"',
                              LiteAgentTokens.success,
                              false,
                            ),
                        };
                        return Padding(
                          padding: const EdgeInsets.only(bottom: 4),
                          child: Container(
                            padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
                            decoration: BoxDecoration(
                              color: dotColor.withValues(alpha: 0.12),
                              borderRadius: BorderRadius.circular(999),
                              border: Border.all(color: dotColor.withValues(alpha: 0.35)),
                            ),
                            child: Row(
                              mainAxisSize: MainAxisSize.min,
                              children: [
                                Icon(Icons.circle, size: 8, color: dotColor),
                                const SizedBox(width: 7),
                                Flexible(
                                  child: Text(
                                    label,
                                    style: TextStyle(
                                      fontSize: 12,
                                      fontWeight: FontWeight.w600,
                                      color: dotColor,
                                    ),
                                    overflow: TextOverflow.ellipsis,
                                  ),
                                ),
                                if (showCancel) ...[
                                  const SizedBox(width: 6),
                                  InkWell(
                                    borderRadius: BorderRadius.circular(999),
                                    onTap: () => unawaited(_mobileVoice.cancelListening()),
                                    child: Padding(
                                      padding: const EdgeInsets.all(2),
                                      child: Icon(Icons.close_rounded, size: 15, color: dotColor),
                                    ),
                                  ),
                                ],
                              ],
                            ),
                          ),
                        );
                      },
                    ),
                    if (!isWelcome) _buildComposerDock(false, online),
                  ],
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final pages = [
      _buildChatTab(),
      HistoryScreen(
        apiClient: widget.apiClient,
        sessions: _sessions,
        activeSessionId: _sessionId,
        onSelectSession: _selectSession,
        onNewChat: _newChat,
        onRefresh: _bootstrap,
      ),
      ToolsHubScreen(apiClient: widget.apiClient),
      SettingsSheet(
        apiClient: widget.apiClient,
        configStore: widget.configStore,
        routePreference: _routePreference,
        themeController: widget.themeController,
        profileController: _profileCtrl,
        notificationController: _notificationCtrl,
        localLlm: _activeLlm,
        onLocalLlmChanged: _handleLocalLlmChanged,
        onVoiceSettingsChanged: () => unawaited(_mobileVoice.syncWithHub()),
        onRouteChanged: (val) => setState(() => _routePreference = val),
        onSaved: _bootstrap,
      ),
    ];

    return CallbackShortcuts(
      bindings: {
        const SingleActivator(LogicalKeyboardKey.keyV, control: true, shift: true):
            () => unawaited(_openVoiceAssistant()),
      },
      child: LayoutBuilder(
        builder: (context, constraints) {
        final isWide = constraints.maxWidth > 900;
        if (isWide) {
          return Scaffold(
            body: Row(
              children: [
                NavigationRail(
                  selectedIndex: _tabIndex,
                  labelType: NavigationRailLabelType.all,
                  onDestinationSelected: (i) => setState(() => _tabIndex = i),
                  destinations: const [
                    NavigationRailDestination(
                      icon: Icon(Icons.chat_bubble_outline),
                      selectedIcon: Icon(Icons.chat_bubble),
                      label: Text('Chat'),
                    ),
                    NavigationRailDestination(
                      icon: Icon(Icons.history),
                      label: Text('History'),
                    ),
                    NavigationRailDestination(
                      icon: Icon(Icons.extension_outlined),
                      selectedIcon: Icon(Icons.extension),
                      label: Text('Tools'),
                    ),
                    NavigationRailDestination(
                      icon: Icon(Icons.tune_outlined),
                      selectedIcon: Icon(Icons.tune),
                      label: Text('Settings'),
                    ),
                  ],
                ),
                const VerticalDivider(width: 1),
                Expanded(child: IndexedStack(index: _tabIndex, children: pages)),
              ],
            ),
          );
        }
        return Scaffold(
          body: Stack(
            children: [
              IndexedStack(index: _tabIndex, children: pages),
              ListenableBuilder(
                listenable: _mobileVoice,
                builder: (_, __) {
                  // Show graceful in-app floating robot assistant when native
                  // Android overlay service isn't already floating over all apps.
                  if (_mobileVoice.isBackgroundActive) {
                    return const SizedBox.shrink();
                  }
                  return FloatingLiteAgentOverlay(
                    apiClient: widget.apiClient,
                    voiceController: _mobileVoice,
                    voiceService: _voice,
                    sessionIdGetter: () => _sessionId,
                    onSessionChanged: (sid) {
                      if (mounted) _sessionId = sid;
                    },
                    onOpenSettings: () => setState(() => _tabIndex = 3),
                    onTurnCompleted: () => unawaited(_bootstrap()),
                  );
                },
              ),
            ],
          ),
          bottomNavigationBar: NavigationBar(
            selectedIndex: _tabIndex,
            onDestinationSelected: (i) => setState(() => _tabIndex = i),
            destinations: const [
              NavigationDestination(
                icon: Icon(Icons.chat_bubble_outline),
                selectedIcon: Icon(Icons.chat_bubble),
                label: 'Chat',
              ),
              NavigationDestination(
                icon: Icon(Icons.history),
                label: 'History',
              ),
              NavigationDestination(
                icon: Icon(Icons.extension_outlined),
                selectedIcon: Icon(Icons.extension),
                label: 'Tools',
              ),
              NavigationDestination(
                icon: Icon(Icons.tune_outlined),
                selectedIcon: Icon(Icons.tune),
                label: 'Settings',
              ),
            ],
          ),
        );
      },
      ),
    );
  }
}
