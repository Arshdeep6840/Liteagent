import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:receive_sharing_intent/receive_sharing_intent.dart';

import '../../core/api_client.dart';
import '../../core/secure_storage.dart';
import '../approvals/approval_card.dart';
import '../automation/jobs_screen.dart';
import '../knowledge/knowledge_drawer.dart';
import '../memory/memory_screen.dart';
import '../offline/connectivity.dart';
import '../offline/local_llm.dart';
import '../offline/task_queue.dart';
import '../settings/settings_sheet.dart';

class ChatScreen extends StatefulWidget {
  final LiteAgentApiClient apiClient;
  final SecureConfigStore configStore;
  final HubConnectivityWatcher? connectivityWatcher;
  final OfflineLocalLlmService? localLlm;
  final OfflineTaskQueue? taskQueue;

  const ChatScreen({
    super.key,
    required this.apiClient,
    required this.configStore,
    this.connectivityWatcher,
    this.localLlm,
    this.taskQueue,
  });

  @override
  State<ChatScreen> createState() => _ChatScreenState();
}

class _ChatScreenState extends State<ChatScreen> {
  final _promptCtrl = TextEditingController();
  final _notifier = LocalApprovalNotifier();
  final List<Map<String, dynamic>> _sessions = [];
  final List<Map<String, dynamic>> _items = [];
  final List<Map<String, dynamic>> _approvals = [];
  final List<String> _pendingImagesB64 = [];

  late final HubConnectivityWatcher _watcher;
  late final OfflineTaskQueue _taskQueue;
  StreamSubscription<SseEvent>? _chatSub;
  StreamSubscription<SseEvent>? _eventsSub;
  StreamSubscription<String>? _localSub;
  StreamSubscription<List<SharedMediaFile>>? _shareSub;

  String? _sessionId;
  String? _taskRunId;
  String _routePreference = 'auto';
  bool _streaming = false;

  @override
  void initState() {
    super.initState();
    _taskQueue = widget.taskQueue ?? OfflineTaskQueue();
    _watcher = widget.connectivityWatcher ??
        HubConnectivityWatcher(
          apiClient: widget.apiClient,
          onReconnect: () async {
            await _taskQueue.flushAll(widget.apiClient);
            if (_sessionId != null) await _selectSession(_sessionId!);
          },
        );
    _watcher.addListener(_onConnectivityChanged);
    _watcher.start();
    _notifier.init();
    _bootstrap();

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

  void _onConnectivityChanged() {
    if (mounted) setState(() {});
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

  Future<void> _bootstrap() async {
    try {
      final sessions = await widget.apiClient.listSessions();
      if (!mounted) return;
      setState(() {
        _sessions
          ..clear()
          ..addAll(sessions);
      });
      if (sessions.isNotEmpty && _sessionId == null) {
        await _selectSession('${sessions.first['id']}');
      }
    } catch (_) {
      // unconfigured token or offline
    }
  }

  Future<void> _selectSession(String sessionId) async {
    await _eventsSub?.cancel();
    final page = await widget.apiClient.fetchSessionHistory(sessionId, limit: 50, offset: 0);
    if (!mounted) return;
    setState(() {
      _sessionId = sessionId;
      _items
        ..clear()
        ..addAll(page.messages.map((m) => {'kind': 'message', ...m}))
        ..addAll(page.toolTraces.map((t) => {'kind': 'tool', ...t}));
      _approvals.clear();
    });
    _eventsSub = widget.apiClient.subscribeSessionEvents(sessionId).listen(
      (ev) {
        if (!mounted) return;
        if (ev.event == 'approval_required') {
          setState(() => _approvals.add(ev.data));
          _notifier.showApprovalAlert(
            approvalId: '${ev.data['approval_id']}',
            toolName: '${ev.data['tool_name']}',
            riskTier: (ev.data['risk_tier'] as num?)?.toInt() ?? 1,
          );
        } else if (ev.event == 'done' && !_streaming) {
          _selectSession(sessionId);
        }
      },
      onError: (_) {},
    );
  }

  void _newChat() {
    _eventsSub?.cancel();
    setState(() {
      _sessionId = null;
      _items.clear();
      _approvals.clear();
    });
  }

  String? _resolvedModelOverride() {
    if (_routePreference == 'fast') return 'qwen2.5:3b';
    if (_routePreference == 'heavy') return 'llama3.1:8b';
    return null;
  }

  void _send([String? overridePrompt]) {
    final prompt = (overridePrompt ?? _promptCtrl.text).trim();
    if (prompt.isEmpty || _streaming) return;
    _promptCtrl.clear();

    if (!_watcher.isOnline && widget.localLlm != null) {
      setState(() {
        _streaming = true;
        _items.add({'kind': 'message', 'role': 'user', 'content': prompt});
        _items.add({'kind': 'message', 'role': 'assistant', 'content': ''});
      });
      _localSub = widget.localLlm!.generate(prompt).listen(
        (tok) {
          if (!mounted) return;
          setState(() => _items.last['content'] = '${_items.last['content']}$tok');
        },
        onDone: () {
          if (mounted) setState(() => _streaming = false);
        },
        onError: (_) {
          if (mounted) setState(() => _streaming = false);
        },
      );
      return;
    }

    final images = List<String>.from(_pendingImagesB64);
    _pendingImagesB64.clear();

    setState(() {
      _streaming = true;
      _items.add({'kind': 'message', 'role': 'user', 'content': prompt});
      _items.add({'kind': 'message', 'role': 'assistant', 'content': ''});
    });

    _chatSub = widget.apiClient
        .streamChat(
          prompt: prompt,
          sessionId: _sessionId,
          modelOverride: _resolvedModelOverride(),
          images: images,
        )
        .listen(
      (ev) {
        if (!mounted) return;
        setState(() {
          if (ev.event == 'status') {
            _sessionId = ev.data['session_id']?.toString();
            _taskRunId = ev.data['task_run_id']?.toString();
          } else if (ev.event == 'token') {
            _items.last['content'] = '${_items.last['content']}${ev.data['delta']}';
          } else if (ev.event == 'tool_start') {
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
          } else if (ev.event == 'approval_required') {
            _approvals.add(ev.data);
          } else if (ev.event == 'done') {
            _streaming = false;
            _taskRunId = null;
          }
        });
        if (ev.event == 'done') _bootstrap();
      },
      onDone: () {
        if (mounted) setState(() => _streaming = false);
      },
      onError: (_) {
        if (mounted) setState(() => _streaming = false);
      },
    );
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
    await _chatSub?.cancel();
    await _localSub?.cancel();
    if (runId != null) await widget.apiClient.cancelTask(runId);
    if (mounted) setState(() => _streaming = false);
  }

  @override
  void dispose() {
    _chatSub?.cancel();
    _eventsSub?.cancel();
    _localSub?.cancel();
    _shareSub?.cancel();
    _watcher.removeListener(_onConnectivityChanged);
    if (widget.connectivityWatcher == null) _watcher.dispose();
    if (widget.taskQueue == null) _taskQueue.close();
    _promptCtrl.dispose();
    super.dispose();
  }

  Widget _buildSidebar({bool closeOnSelect = false}) {
    return Container(
      width: 260,
      color: const Color(0xFF111827),
      child: Column(
        children: [
          Padding(
            padding: const EdgeInsets.fromLTRB(12, 14, 12, 8),
            child: Row(
              children: [
                const Expanded(
                  child: Text('Sessions', style: TextStyle(fontWeight: FontWeight.bold)),
                ),
                FilledButton.icon(
                  onPressed: () {
                    _newChat();
                    if (closeOnSelect) Navigator.of(context).pop();
                  },
                  icon: const Icon(Icons.add, size: 16),
                  label: const Text('New'),
                ),
              ],
            ),
          ),
          const Divider(height: 1),
          Expanded(
            child: ListView.builder(
              itemCount: _sessions.length,
              itemBuilder: (_, idx) {
                final s = _sessions[idx];
                final id = '${s['id']}';
                return ListTile(
                  selected: id == _sessionId,
                  dense: true,
                  leading: const Icon(Icons.chat_bubble_outline, size: 16),
                  title: Text(
                    '${s['title']}',
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                  ),
                  onTap: () {
                    _selectSession(id);
                    if (closeOnSelect) Navigator.of(context).pop();
                  },
                );
              },
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildEmptyState() {
    const prompts = [
      'List files in my workspace',
      'Search my knowledge base',
      'Explain SQLite WAL mode concisely',
    ];
    return Center(
      child: Padding(
        padding: const EdgeInsets.all(24),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            const Icon(Icons.bolt, size: 42, color: Color(0xFF0EA5E9)),
            const SizedBox(height: 10),
            const Text(
              'Local-First AI Assistant',
              style: TextStyle(fontSize: 18, fontWeight: FontWeight.bold),
            ),
            const SizedBox(height: 6),
            Text(
              _watcher.isOnline
                  ? 'Connected to Hub with 3-tier HITL safety.'
                  : 'Offline Mode — local chat & task queue active.',
              style: TextStyle(color: Colors.grey.shade400),
            ),
            const SizedBox(height: 16),
            Wrap(
              spacing: 8,
              runSpacing: 8,
              alignment: WrapAlignment.center,
              children: prompts
                  .map(
                    (p) => ActionChip(
                      label: Text(p),
                      onPressed: () => _send(p),
                    ),
                  )
                  .toList(),
            ),
          ],
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final online = _watcher.isOnline;
    return LayoutBuilder(
      builder: (context, constraints) {
        final isWide = constraints.maxWidth > 900;
        return Scaffold(
          drawer: isWide ? null : Drawer(child: SafeArea(child: _buildSidebar(closeOnSelect: true))),
          appBar: AppBar(
            title: Row(
              children: [
                const Text('LiteAgent'),
                const SizedBox(width: 10),
                Chip(
                  visualDensity: VisualDensity.compact,
                  avatar: Icon(
                    Icons.circle,
                    size: 10,
                    color: online ? Colors.greenAccent : Colors.amber,
                  ),
                  label: Text(online ? 'Online' : 'Offline', style: const TextStyle(fontSize: 12)),
                ),
              ],
            ),
            actions: [
              IconButton(
                tooltip: 'Knowledge (RAG)',
                icon: const Icon(Icons.folder_outlined),
                onPressed: () => Navigator.of(context).push(
                  MaterialPageRoute(builder: (_) => KnowledgeDrawer(apiClient: widget.apiClient)),
                ),
              ),
              IconButton(
                tooltip: 'Long-Term Memory',
                icon: const Icon(Icons.psychology_outlined),
                onPressed: () => Navigator.of(context).push(
                  MaterialPageRoute(builder: (_) => MemoryScreen(apiClient: widget.apiClient)),
                ),
              ),
              IconButton(
                tooltip: 'Scheduled Jobs',
                icon: const Icon(Icons.schedule_outlined),
                onPressed: () => Navigator.of(context).push(
                  MaterialPageRoute(builder: (_) => JobsScreen(apiClient: widget.apiClient)),
                ),
              ),
              IconButton(
                tooltip: 'Status & Settings',
                icon: const Icon(Icons.tune),
                onPressed: () => Navigator.of(context).push(
                  MaterialPageRoute(
                    builder: (_) => SettingsSheet(
                      apiClient: widget.apiClient,
                      configStore: widget.configStore,
                      routePreference: _routePreference,
                      onRouteChanged: (val) => setState(() => _routePreference = val),
                      onSaved: _bootstrap,
                    ),
                  ),
                ),
              ),
            ],
          ),
          body: Row(
            children: [
              if (isWide) _buildSidebar(),
              Expanded(
                child: Center(
                  child: ConstrainedBox(
                    constraints: const BoxConstraints(maxWidth: 860),
                    child: Column(
                      children: [
                        Expanded(
                          child: _items.isEmpty
                              ? _buildEmptyState()
                              : ListView.builder(
                                  padding: const EdgeInsets.all(14),
                                  itemCount: _items.length,
                                  itemBuilder: (_, idx) {
                                    final item = _items[idx];
                                    if (item['kind'] == 'tool') {
                                      return Card(
                                        margin: const EdgeInsets.symmetric(vertical: 4),
                                        child: ExpansionTile(
                                          leading: const Icon(Icons.build_outlined, size: 18),
                                          title: Text(
                                            'Tool: ${item['tool_name']} (Tier ${item['risk_tier']})',
                                          ),
                                          children: [
                                            Padding(
                                              padding: const EdgeInsets.all(10),
                                              child: SelectableText(
                                                '${item['output_preview'] ?? item['args'] ?? ''}',
                                              ),
                                            ),
                                          ],
                                        ),
                                      );
                                    }
                                    final isUser = item['role'] == 'user';
                                    return Align(
                                      alignment:
                                          isUser ? Alignment.centerRight : Alignment.centerLeft,
                                      child: Container(
                                        margin: const EdgeInsets.symmetric(vertical: 4),
                                        padding: const EdgeInsets.symmetric(
                                          horizontal: 14,
                                          vertical: 10,
                                        ),
                                        constraints: const BoxConstraints(maxWidth: 680),
                                        decoration: BoxDecoration(
                                          color: isUser
                                              ? const Color(0xFF0284C7)
                                              : const Color(0xFF1E293B),
                                          border: isUser
                                              ? null
                                              : Border.all(color: const Color(0xFF334155)),
                                          borderRadius: BorderRadius.circular(14),
                                        ),
                                        child: SelectableText('${item['content']}'),
                                      ),
                                    );
                                  },
                                ),
                        ),
                        for (final ap in _approvals)
                          Padding(
                            padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 4),
                            child: ApprovalCard(
                              approval: ap,
                              onDecide: (decision, modifiedArgs) async {
                                await widget.apiClient.decideApproval(
                                  approvalId: '${ap['approval_id']}',
                                  decision: decision,
                                  modifiedArgs: modifiedArgs,
                                );
                                if (mounted) {
                                  setState(() => _approvals.remove(ap));
                                }
                              },
                            ),
                          ),
                        if (_pendingImagesB64.isNotEmpty)
                          Padding(
                            padding: const EdgeInsets.symmetric(horizontal: 12),
                            child: Align(
                              alignment: Alignment.centerLeft,
                              child: Chip(
                                avatar: const Icon(Icons.image_outlined, size: 16),
                                label: Text('${_pendingImagesB64.length} image(s) attached'),
                                onDeleted: () => setState(() => _pendingImagesB64.clear()),
                              ),
                            ),
                          ),
                        Padding(
                          padding: const EdgeInsets.all(12),
                          child: Row(
                            children: [
                              Expanded(
                                child: TextField(
                                  controller: _promptCtrl,
                                  decoration: const InputDecoration(hintText: 'Ask LiteAgent…'),
                                  onSubmitted: (_) => _send(),
                                ),
                              ),
                              const SizedBox(width: 8),
                              if (!online)
                                OutlinedButton(
                                  onPressed: _queueForHub,
                                  child: const Text('Queue for Hub'),
                                ),
                              if (!online) const SizedBox(width: 8),
                              _streaming
                                  ? FilledButton.icon(
                                      onPressed: _stop,
                                      style: FilledButton.styleFrom(backgroundColor: Colors.red),
                                      icon: const Icon(Icons.stop, size: 18),
                                      label: const Text('Stop'),
                                    )
                                  : FilledButton.icon(
                                      onPressed: _send,
                                      icon: const Icon(Icons.send, size: 18),
                                      label: const Text('Send'),
                                    ),
                            ],
                          ),
                        ),
                      ],
                    ),
                  ),
                ),
              ),
            ],
          ),
        );
      },
    );
  }
}
