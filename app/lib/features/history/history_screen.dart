import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../../core/api_client.dart';
import '../../core/theme.dart';
import '../common/ui_components.dart';

/// Searchable, date-grouped conversation history screen.
class HistoryScreen extends StatefulWidget {
  final LiteAgentApiClient apiClient;
  final List<Map<String, dynamic>> sessions;
  final String? activeSessionId;
  final ValueChanged<String> onSelectSession;
  final VoidCallback onNewChat;
  final Future<void> Function() onRefresh;

  const HistoryScreen({
    super.key,
    required this.apiClient,
    required this.sessions,
    required this.activeSessionId,
    required this.onSelectSession,
    required this.onNewChat,
    required this.onRefresh,
  });

  @override
  State<HistoryScreen> createState() => _HistoryScreenState();
}

class _HistoryScreenState extends State<HistoryScreen> {
  final _searchCtrl = TextEditingController();
  String _query = '';
  String? _error;

  @override
  void dispose() {
    _searchCtrl.dispose();
    super.dispose();
  }

  String _bucketFor(Map<String, dynamic> s) {
    final raw = s['updated_at']?.toString() ?? s['created_at']?.toString() ?? '';
    final dt = DateTime.tryParse(raw)?.toLocal();
    if (dt == null) return 'Earlier';
    final now = DateTime.now();
    final today = DateTime(now.year, now.month, now.day);
    final d = DateTime(dt.year, dt.month, dt.day);
    final diff = today.difference(d).inDays;
    if (diff <= 0) return 'Today';
    if (diff == 1) return 'Yesterday';
    return 'Earlier';
  }

  Future<void> _deleteSession(Map<String, dynamic> s) async {
    final id = '${s['id']}';
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Delete conversation?'),
        content: Text('Remove "${s['title']}" permanently?'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
          FilledButton(
            style: FilledButton.styleFrom(backgroundColor: LiteAgentTokens.danger),
            onPressed: () => Navigator.pop(ctx, true),
            child: const Text('Delete'),
          ),
        ],
      ),
    );
    if (confirmed != true) return;
    try {
      await widget.apiClient.deleteSession(id);
      HapticFeedback.lightImpact();
      await widget.onRefresh();
    } catch (e) {
      if (mounted) setState(() => _error = 'Delete failed: $e');
    }
  }

  @override
  Widget build(BuildContext context) {
    final q = _query.trim().toLowerCase();
    final filtered = widget.sessions.where((s) {
      if (q.isEmpty) return true;
      return '${s['title'] ?? ''}'.toLowerCase().contains(q);
    }).toList();

    final grouped = <String, List<Map<String, dynamic>>>{
      'Today': [],
      'Yesterday': [],
      'Earlier': [],
    };
    for (final s in filtered) {
      grouped[_bucketFor(s)]!.add(s);
    }

    return Scaffold(
      appBar: AppBar(
        title: const Text('History'),
        actions: [
          IconButton(
            tooltip: 'New chat',
            icon: const Icon(Icons.add_comment_outlined),
            onPressed: widget.onNewChat,
          ),
        ],
      ),
      body: RefreshIndicator(
        onRefresh: () async {
          setState(() => _error = null);
          try {
            await widget.onRefresh();
          } catch (e) {
            if (mounted) setState(() => _error = 'Could not load history: $e');
          }
        },
        child: ListView(
          padding: const EdgeInsets.all(LiteAgentTokens.lg),
          children: [
            TextField(
              controller: _searchCtrl,
              decoration: InputDecoration(
                hintText: 'Search conversations…',
                prefixIcon: const Icon(Icons.search),
                suffixIcon: _query.isEmpty
                    ? null
                    : IconButton(
                        tooltip: 'Clear search',
                        icon: const Icon(Icons.close),
                        onPressed: () {
                          _searchCtrl.clear();
                          setState(() => _query = '');
                        },
                      ),
              ),
              onChanged: (v) => setState(() => _query = v),
            ),
            if (_error != null) ...[
              const SizedBox(height: LiteAgentTokens.md),
              ErrorBannerView(message: _error!, onRetry: widget.onRefresh),
            ],
            const SizedBox(height: LiteAgentTokens.md),
            if (filtered.isEmpty)
              EmptyStateView(
                icon: Icons.chat_bubble_outline,
                title: _query.isEmpty ? 'No conversations yet' : 'No matching chats',
                subtitle: _query.isEmpty
                    ? 'Start a chat to build your conversation history.'
                    : 'Try a different search keyword.',
                action: FilledButton.icon(
                  onPressed: widget.onNewChat,
                  icon: const Icon(Icons.add, size: 18),
                  label: const Text('New Chat'),
                ),
              )
            else
              for (final entry in grouped.entries)
                if (entry.value.isNotEmpty) ...[
                  Padding(
                    padding: const EdgeInsets.fromLTRB(4, 12, 4, 6),
                    child: Text(
                      entry.key,
                      style: Theme.of(context).textTheme.labelMedium?.copyWith(
                            fontWeight: FontWeight.w700,
                            color: Theme.of(context).colorScheme.onSurfaceVariant,
                          ),
                    ),
                  ),
                  for (final s in entry.value)
                    Padding(
                      padding: const EdgeInsets.only(bottom: 8),
                      child: Card(
                        child: ListTile(
                          selected: '${s['id']}' == widget.activeSessionId,
                          shape: RoundedRectangleBorder(
                            borderRadius: BorderRadius.circular(LiteAgentTokens.radiusLg),
                          ),
                          leading: const Icon(Icons.chat_bubble_outline, size: 20),
                          title: Text(
                            '${s['title'] ?? 'New Session'}',
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                          ),
                          subtitle: Text(
                            '${s['active_model'] ?? ''}',
                            style: const TextStyle(fontSize: 12),
                          ),
                          trailing: PopupMenuButton<String>(
                            tooltip: 'Conversation options',
                            onSelected: (val) {
                              if (val == 'open') widget.onSelectSession('${s['id']}');
                              if (val == 'delete') _deleteSession(s);
                            },
                            itemBuilder: (_) => const [
                              PopupMenuItem(value: 'open', child: Text('Open')),
                              PopupMenuItem(
                                value: 'delete',
                                child: Text(
                                  'Delete',
                                  style: TextStyle(color: LiteAgentTokens.danger),
                                ),
                              ),
                            ],
                          ),
                          onTap: () => widget.onSelectSession('${s['id']}'),
                        ),
                      ),
                    ),
                ],
          ],
        ),
      ),
    );
  }
}
