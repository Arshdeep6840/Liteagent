import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:receive_sharing_intent/receive_sharing_intent.dart';

import '../../core/api_client.dart';
import '../../core/secure_storage.dart';
import '../approvals/approval_card.dart';
import '../knowledge/knowledge_drawer.dart';
import '../settings/settings_sheet.dart';

class ChatScreen extends StatefulWidget {
  final LiteAgentApiClient apiClient;
  final SecureConfigStore configStore;

  const ChatScreen({super.key, required this.apiClient, required this.configStore});

  @override
  State<ChatScreen> createState() => _ChatScreenState();
}

class _ChatScreenState extends State<ChatScreen> {
  final _promptCtrl = TextEditingController();
  final List<Map<String, dynamic>> _messages = [];
  final List<Map<String, dynamic>> _approvals = [];
  StreamSubscription<SseEvent>? _chatSub;
  StreamSubscription<SseEvent>? _eventsSub;
  StreamSubscription<List<SharedMediaFile>>? _shareSub;
  final List<String> _pendingImagesB64 = [];
  String? _sessionId;
  String? _taskRunId;
  bool _streaming = false;

  @override
  void initState() {
    super.initState();
    _bootstrap();
    _shareSub = ReceiveSharingIntent.instance.getMediaStream().listen(_handleSharedFiles);
    ReceiveSharingIntent.instance.getInitialMedia().then(_handleSharedFiles);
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
      if (sessions.isNotEmpty) {
        await _selectSession('${sessions.first['id']}');
      }
    } catch (_) {
      // unconfigured token
    }
  }

  Future<void> _selectSession(String sessionId) async {
    await _eventsSub?.cancel();
    final msgs = await widget.apiClient.listMessages(sessionId);
    if (!mounted) return;
    setState(() {
      _sessionId = sessionId;
      _messages
        ..clear()
        ..addAll(msgs);
      _approvals.clear();
    });
    _eventsSub = widget.apiClient.subscribeSessionEvents(sessionId).listen((ev) {
      if (!mounted) return;
      if (ev.event == 'approval_required') {
        setState(() => _approvals.add(ev.data));
      } else if (ev.event == 'done' && !_streaming) {
        _selectSession(sessionId);
      }
    });
  }

  void _send() {
    final prompt = _promptCtrl.text.trim();
    if (prompt.isEmpty || _streaming) return;
    _promptCtrl.clear();
    setState(() {
      _streaming = true;
      _messages.add({'role': 'user', 'content': prompt});
      _messages.add({'role': 'assistant', 'content': ''});
    });

    _chatSub = widget.apiClient.streamChat(prompt: prompt, sessionId: _sessionId).listen(
      (ev) {
        if (!mounted) return;
        setState(() {
          if (ev.event == 'status') {
            _sessionId = ev.data['session_id']?.toString();
            _taskRunId = ev.data['task_run_id']?.toString();
          } else if (ev.event == 'token') {
            _messages.last['content'] = '${_messages.last['content']}${ev.data['delta']}';
          } else if (ev.event == 'approval_required') {
            _approvals.add(ev.data);
          } else if (ev.event == 'done') {
            _streaming = false;
            _taskRunId = null;
          }
        });
      },
      onDone: () {
        if (mounted) setState(() => _streaming = false);
      },
      onError: (_) {
        if (mounted) setState(() => _streaming = false);
      },
    );
  }

  Future<void> _stop() async {
    final runId = _taskRunId;
    await _chatSub?.cancel();
    if (runId != null) await widget.apiClient.cancelTask(runId);
    if (mounted) setState(() => _streaming = false);
  }

  @override
  void dispose() {
    _chatSub?.cancel();
    _eventsSub?.cancel();
    _shareSub?.cancel();
    _promptCtrl.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: const Text('LiteAgent'),
        actions: [
          IconButton(
            icon: const Icon(Icons.folder_outlined),
            onPressed: () => Navigator.of(context).push(
              MaterialPageRoute(builder: (_) => KnowledgeDrawer(apiClient: widget.apiClient)),
            ),
          ),
          IconButton(
            icon: const Icon(Icons.tune),
            onPressed: () => Navigator.of(context).push(
              MaterialPageRoute(
                builder: (_) => SettingsSheet(
                  apiClient: widget.apiClient,
                  configStore: widget.configStore,
                  onSaved: _bootstrap,
                ),
              ),
            ),
          ),
        ],
      ),
      body: Column(
        children: [
          Expanded(
            child: ListView.builder(
              padding: const EdgeInsets.all(12),
              itemCount: _messages.length,
              itemBuilder: (_, idx) {
                final m = _messages[idx];
                return ListTile(
                  title: Text('${m['role']}'),
                  subtitle: SelectableText('${m['content']}'),
                );
              },
            ),
          ),
          ..._approvals.map(
            (a) => ApprovalCard(
              approval: a,
              onDecide: (d, mod) async {
                await widget.apiClient.decideApproval(
                  approvalId: '${a['approval_id']}',
                  decision: d,
                  modifiedArgs: mod,
                );
                if (mounted) setState(() => _approvals.remove(a));
              },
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
                  ),
                ),
                const SizedBox(width: 8),
                if (_streaming)
                  FilledButton(onPressed: _stop, child: const Text('Stop'))
                else
                  FilledButton(onPressed: _send, child: const Text('Send')),
              ],
            ),
          ),
        ],
      ),
    );
  }
}
