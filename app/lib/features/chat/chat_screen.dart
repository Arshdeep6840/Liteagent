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
import '../common/ui_components.dart';
import '../device_control/mobile_bridge.dart';
import '../history/history_screen.dart';
<<<<<<< HEAD
import '../notifications/local_notification_service.dart';
import '../notifications/notification_controller.dart';
import '../notifications/notification_models.dart';
import '../notifications/notification_panel.dart';
=======
import '../offline/canonical_sync.dart';
>>>>>>> fccd8bce5157d41ea0481f46aa6b138cfc7f10f0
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
import '../voice/voice_controller.dart';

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
<<<<<<< HEAD
  late final DeveloperProfileController _profileCtrl;
=======
  LocalAgentRunner? _localRunner;
  OfflineLocalLlmService? _activeLlm;
  late final VoiceService _voice;
  late final LocalResourceOrchestrator _resources;
>>>>>>> fccd8bce5157d41ea0481f46aa6b138cfc7f10f0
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
  String _genStage = '';
  bool _streaming = false;
  bool _authValid = false;
  bool _listening = false;
  bool _speakReplies = false;
  bool _syncing = false;

  static const _shortcuts = <(IconData, String, String)>[
    (Icons.auto_awesome_outlined, 'Ask anything', 'Give me a concise briefing on my PC status'),
    (Icons.code_rounded, 'Write code', 'Write a clean Python script to organize files by extension'),
    (Icons.notes_rounded, 'Summarize text', 'Summarize the latest notes in my workspace'),
    (Icons.travel_explore_outlined, 'Research a topic', 'Search the web for the latest local LLM updates'),
    (Icons.description_outlined, 'Analyze a file', 'List files in my workspace and highlight key docs'),
    (Icons.task_alt_outlined, 'Create a task', 'Check my PC CPU, RAM, and free disk space'),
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
<<<<<<< HEAD
    _profileCtrl = DeveloperProfileController(apiClient: widget.apiClient)..start();
=======
    _voice = widget.voiceService ??
        VoiceService(
          hubClient: VoiceLoopClient(
            baseUrl: widget.apiClient.baseUrl,
            apiToken: widget.apiClient.apiToken,
          ),
          local: NativeLocalVoiceAdapter(),
          resources: widget.resourceOrchestrator,
        );
    _resources = widget.resourceOrchestrator ?? _voice.resources;
    _activeLlm = widget.localLlm;
    _syncLocalRunner();
>>>>>>> fccd8bce5157d41ea0481f46aa6b138cfc7f10f0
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
    } else if (state == AppLifecycleState.paused || state == AppLifecycleState.detached) {
      _watcher.pause();
    }
  }

  @override
  void didHaveMemoryPressure() {
    // Flutter surfaces OS pressure on Android/iOS; shed non-LLM helpers first.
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

  Future<void> _toggleListening() async {
    if (_listening) {
      await _voice.stopListening();
      if (mounted) setState(() => _listening = false);
      return;
    }
    HapticFeedback.selectionClick();
    setState(() => _listening = true);
    final text = await _voice.transcribe(
      onPartial: (partial) {
        if (mounted) {
          _promptCtrl.text = partial;
          _promptCtrl.selection = TextSelection.collapsed(offset: partial.length);
        }
      },
    );
    if (!mounted) return;
    setState(() => _listening = false);
    final finalText = (text ?? '').trim();
    if (finalText.isEmpty) return;
    _promptCtrl.text = finalText;
    _promptCtrl.selection = TextSelection.collapsed(offset: finalText.length);
    _send();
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
    if (widget.voiceService == null) unawaited(_voice.dispose());
    _promptCtrl.dispose();
    _scrollCtrl.dispose();
    super.dispose();
  }

  Widget _buildWelcomeState() {
    final theme = Theme.of(context);
    final online = _watcher.isOnline;
    return ListView(
      padding: const EdgeInsets.symmetric(
        horizontal: LiteAgentTokens.lg,
        vertical: LiteAgentTokens.xl,
      ),
      children: [
        const SizedBox(height: LiteAgentTokens.lg),
        Center(
          child: Container(
            width: 56,
            height: 56,
            decoration: BoxDecoration(
              color: theme.colorScheme.primary.withValues(alpha: 0.14),
              borderRadius: BorderRadius.circular(18),
            ),
            child: Icon(Icons.bolt_rounded, size: 30, color: theme.colorScheme.primary),
          ),
        ),
        const SizedBox(height: LiteAgentTokens.lg),
        Text(
          'How can I help today?',
          textAlign: TextAlign.center,
          style: theme.textTheme.headlineSmall?.copyWith(fontWeight: FontWeight.w700),
        ),
        const SizedBox(height: 6),
        Text(
          online
              ? (_authValid
                  ? 'Connected automatically — private local AI ready.'
                  : 'Open Settings to generate or paste your personal token.')
              : 'Offline mode active — local model & queued tasks ready.',
          textAlign: TextAlign.center,
          style: theme.textTheme.bodyMedium?.copyWith(
            color: theme.colorScheme.onSurfaceVariant,
          ),
        ),
        if (!_authValid) ...[
          const SizedBox(height: LiteAgentTokens.md),
          Center(
            child: FilledButton.icon(
              onPressed: () => setState(() => _tabIndex = 3),
              icon: const Icon(Icons.key_outlined, size: 18),
              label: const Text('Connect / Generate Token'),
            ),
          ),
        ],
        const SizedBox(height: LiteAgentTokens.xl),
        GridView.count(
          crossAxisCount: 2,
          crossAxisSpacing: LiteAgentTokens.sm,
          mainAxisSpacing: LiteAgentTokens.sm,
          shrinkWrap: true,
          physics: const NeverScrollableScrollPhysics(),
          childAspectRatio: 1.85,
          children: [
            for (final sc in _shortcuts)
              Card(
                child: InkWell(
                  borderRadius: BorderRadius.circular(LiteAgentTokens.radiusLg),
                  onTap: () => _send(sc.$3),
                  child: Padding(
                    padding: const EdgeInsets.all(LiteAgentTokens.md),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      mainAxisAlignment: MainAxisAlignment.center,
                      children: [
                        Icon(sc.$1, size: 18, color: theme.colorScheme.primary),
                        const SizedBox(height: 6),
                        Text(
                          sc.$2,
                          style: const TextStyle(fontWeight: FontWeight.w600, fontSize: 13.5),
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                        ),
                      ],
                    ),
                  ),
                ),
              ),
          ],
        ),
      ],
    );
  }

  Widget _buildMessageTile(Map<String, dynamic> item, int idx) {
    final theme = Theme.of(context);
    if (item['kind'] == 'tool') {
      final tier = (item['risk_tier'] as num?)?.toInt() ?? 1;
      return Padding(
        padding: const EdgeInsets.symmetric(vertical: 4),
        child: Card(
          child: ExpansionTile(
            shape: const Border(),
            collapsedShape: const Border(),
            tilePadding: const EdgeInsets.symmetric(horizontal: 12, vertical: 0),
            leading: const Icon(Icons.build_outlined, size: 16),
            title: Row(
              children: [
                Expanded(
                  child: Text(
                    '${item['tool_name']}',
                    style: const TextStyle(fontFamily: 'monospace', fontSize: 13),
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
                    style: const TextStyle(fontFamily: 'monospace', fontSize: 12),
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
    if (isUser) {
      return Align(
        alignment: Alignment.centerRight,
        child: Container(
          margin: const EdgeInsets.only(top: 12, bottom: 4, left: 48),
          padding: const EdgeInsets.symmetric(horizontal: 15, vertical: 11),
          constraints: const BoxConstraints(maxWidth: 640),
          decoration: BoxDecoration(
            color: theme.colorScheme.primary,
            borderRadius: const BorderRadius.only(
              topLeft: Radius.circular(18),
              topRight: Radius.circular(18),
              bottomLeft: Radius.circular(18),
              bottomRight: Radius.circular(6),
            ),
          ),
          child: LinkifiedSelectableText(
            text: content,
            style: const TextStyle(color: Colors.white, fontSize: 15, height: 1.4),
            linkColor: Colors.white,
          ),
        ),
      );
    }

    final isLast = idx == _items.length - 1;
    return Padding(
      padding: const EdgeInsets.only(top: 6, bottom: 10),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          if (content.isNotEmpty) RichMessageView(text: content),
          if (content.isEmpty && _streaming && isLast)
            Padding(
              padding: const EdgeInsets.symmetric(vertical: 6),
              child: Text(
                _genStage.isEmpty ? 'Thinking…' : _genStage,
                style: TextStyle(color: theme.colorScheme.onSurfaceVariant, fontSize: 14),
              ),
            ),
          if (content.isNotEmpty && (!isLast || !_streaming))
            Row(
              mainAxisSize: MainAxisSize.min,
              children: [
                IconButton(
                  tooltip: 'Copy response',
                  visualDensity: VisualDensity.compact,
                  icon: const Icon(Icons.copy_rounded, size: 17),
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
                    icon: const Icon(Icons.refresh_rounded, size: 18),
                    onPressed: () => _send(_lastUserPrompt),
                  ),
                IconButton(
                  tooltip: 'Share response',
                  visualDensity: VisualDensity.compact,
                  icon: const Icon(Icons.share_outlined, size: 17),
                  onPressed: () => MobileDeviceBridge.shareText(content),
                ),
              ],
            ),
        ],
      ),
    );
  }

  Widget _buildChatTab() {
    final online = _watcher.isOnline;
    final theme = Theme.of(context);
    return Scaffold(
      appBar: AppBar(
        titleSpacing: LiteAgentTokens.lg,
        title: Row(
          children: [
            Icon(Icons.bolt_rounded, color: theme.colorScheme.primary, size: 22),
            const SizedBox(width: 6),
            Flexible(
              child: Text(
                _sessionTitle ?? 'Lite Agent',
                overflow: TextOverflow.ellipsis,
              ),
            ),
            const SizedBox(width: 8),
            Tooltip(
              message: online ? 'Connected to Hub' : 'Offline Mode',
              child: Icon(
                Icons.circle,
                size: 8,
                color: online ? LiteAgentTokens.success : LiteAgentTokens.warning,
              ),
            ),
          ],
        ),
        actions: [
          ListenableBuilder(
            listenable: _notificationCtrl,
            builder: (ctx, _) {
              final count = _notificationCtrl.unreadCount;
              return IconButton(
                tooltip: count > 0 ? '$count unread notifications' : 'Notifications',
                onPressed: _openNotificationCenter,
                icon: Badge.count(
                  count: count,
                  maxCount: 99,
                  isLabelVisible: count > 0,
                  child: const Icon(Icons.notifications_none_rounded),
                ),
              );
            },
          ),
          ListenableBuilder(
            listenable: _profileCtrl,
            builder: (ctx, _) {
              final p = _profileCtrl.profile;
              if (!p.shouldDisplay) return const SizedBox.shrink();
              return IconButton(
                tooltip: p.displayName.isNotEmpty ? p.displayName : 'My Profile',
                onPressed: () => showDeveloperProfileSheet(ctx, controller: _profileCtrl),
                icon: DeveloperProfileAvatar(
                  profile: p,
                  apiClient: widget.apiClient,
                  size: 28,
                ),
              );
            },
          ),
          IconButton(
            tooltip: _speakReplies ? 'Speak replies on' : 'Speak replies',
            icon: Icon(_speakReplies ? Icons.volume_up_rounded : Icons.volume_off_outlined),
            onPressed: _toggleSpeakReplies,
          ),
          if (widget.syncService != null)
            IconButton(
              tooltip: _syncing ? 'Syncing…' : 'Sync now',
              icon: _syncing ? const SizedBox.square(
                dimension: 18,
                child: CircularProgressIndicator(strokeWidth: 2),
              ) : const Icon(Icons.sync_rounded),
              onPressed: _syncing ? null : _runSync,
            ),
          IconButton(
            tooltip: 'New chat',
            icon: const Icon(Icons.add_comment_outlined),
            onPressed: _newChat,
          ),
        ],
      ),
      body: GestureDetector(
        onTap: () => FocusScope.of(context).unfocus(),
        child: Center(
          child: ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 820),
            child: Column(
              children: [
                Expanded(
                  child: _items.isEmpty
                      ? _buildWelcomeState()
                      : ListView.builder(
                          controller: _scrollCtrl,
                          keyboardDismissBehavior: ScrollViewKeyboardDismissBehavior.onDrag,
                          padding: const EdgeInsets.symmetric(
                            horizontal: LiteAgentTokens.lg,
                            vertical: LiteAgentTokens.sm,
                          ),
                          itemCount: _items.length,
                          itemBuilder: (_, idx) => _buildMessageTile(_items[idx], idx),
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
                SafeArea(
                  top: false,
                  child: Padding(
                    padding: const EdgeInsets.fromLTRB(
                      LiteAgentTokens.md,
                      6,
                      LiteAgentTokens.md,
                      LiteAgentTokens.md,
                    ),
                    child: Row(
                      crossAxisAlignment: CrossAxisAlignment.end,
                      children: [
                        IconButton(
                          tooltip: _listening ? 'Stop listening' : 'Voice input',
                          icon: Icon(_listening ? Icons.mic_off_rounded : Icons.mic_rounded),
                          onPressed: _listening ? _toggleListening : (_streaming ? null : _toggleListening),
                        ),
                        IconButton(
                          tooltip: 'Attach image',
                          icon: const Icon(Icons.attach_file_rounded),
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
                              decoration: InputDecoration(
                                hintText: online ? 'Message Lite Agent…' : 'Offline message…',
                                suffixIcon: !online && val.text.trim().isNotEmpty
                                    ? IconButton(
                                        tooltip: 'Queue for Hub',
                                        icon: const Icon(Icons.schedule_send_outlined),
                                        onPressed: _queueForHub,
                                      )
                                    : null,
                              ),
                              onSubmitted: (_) => _send(),
                            ),
                          ),
                        ),
                        const SizedBox(width: 8),
                        _streaming
                            ? IconButton.filled(
                                tooltip: 'Stop generation',
                                style: IconButton.styleFrom(
                                  backgroundColor: LiteAgentTokens.danger,
                                  foregroundColor: Colors.white,
                                  minimumSize: const Size(46, 46),
                                ),
                                icon: const Icon(Icons.stop_rounded),
                                onPressed: _stop,
                              )
                            : ValueListenableBuilder<TextEditingValue>(
                                valueListenable: _promptCtrl,
                                builder: (_, val, __) {
                                  final canSend = val.text.trim().isNotEmpty;
                                  return IconButton.filled(
                                    tooltip: 'Send message',
                                    style: IconButton.styleFrom(
                                      minimumSize: const Size(46, 46),
                                    ),
                                    icon: const Icon(Icons.arrow_upward_rounded),
                                    onPressed: canSend ? () => _send() : null,
                                  );
                                },
                              ),
                      ],
                    ),
                  ),
                ),
              ],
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
<<<<<<< HEAD
        profileController: _profileCtrl,
        notificationController: _notificationCtrl,
=======
        localLlm: _activeLlm,
        onLocalLlmChanged: _handleLocalLlmChanged,
>>>>>>> fccd8bce5157d41ea0481f46aa6b138cfc7f10f0
        onRouteChanged: (val) => setState(() => _routePreference = val),
        onSaved: _bootstrap,
      ),
    ];

    return LayoutBuilder(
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
          body: IndexedStack(index: _tabIndex, children: pages),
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
    );
  }
}
