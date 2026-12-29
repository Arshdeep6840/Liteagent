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
  String _filter = 'All';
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
      final bucket = _bucketFor(s);
      if (_filter != 'All' && bucket != _filter) return false;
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

    const chipColors = [
      Color(0xFF3B82F6),
      Color(0xFF8B5CF6),
      Color(0xFF06B6D4),
      Color(0xFF10B981),
    ];

    return Scaffold(
      backgroundColor: const Color(0xFF0C102E),
      appBar: AppBar(
        backgroundColor: Colors.transparent,
        title: const Text('History', style: TextStyle(fontWeight: FontWeight.w700, color: Colors.white)),
        actions: [
          IconButton(
            tooltip: 'New chat',
            icon: const Icon(Icons.add_comment_outlined, color: Colors.white),
            onPressed: widget.onNewChat,
          ),
        ],
      ),
      body: DecoratedBox(
        decoration: const BoxDecoration(
          gradient: LinearGradient(
            begin: Alignment.topCenter,
            end: Alignment.bottomCenter,
            colors: [Color(0xFF141B4D), Color(0xFF0C102E), Color(0xFF090D24)],
          ),
        ),
        child: RefreshIndicator(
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
              // Filter pills matching mockup ("All", "Today", "Yesterday", "Earlier")
              SizedBox(
                height: 36,
                child: ListView(
                  scrollDirection: Axis.horizontal,
                  children: [
                    for (final label in const ['All', 'Today', 'Yesterday', 'Earlier'])
                      Padding(
                        padding: const EdgeInsets.only(right: 8),
                        child: ChoiceChip(
                          label: Text(label),
                          selected: _filter == label,
                          onSelected: (_) => setState(() => _filter = label),
                          selectedColor: const Color(0xFF4F6EF7),
                          backgroundColor: Colors.white.withValues(alpha: 0.08),
                          labelStyle: TextStyle(
                            color: _filter == label ? Colors.white : Colors.white70,
                            fontWeight: FontWeight.w600,
                            fontSize: 12.5,
                          ),
                          shape: RoundedRectangleBorder(
                            borderRadius: BorderRadius.circular(999),
                            side: BorderSide(
                              color: _filter == label
                                  ? Colors.transparent
                                  : Colors.white.withValues(alpha: 0.14),
                            ),
                          ),
                          showCheckmark: false,
                        ),
                      ),
                  ],
                ),
              ),
              const SizedBox(height: 12),
              TextField(
                controller: _searchCtrl,
                style: const TextStyle(color: Colors.white),
                decoration: InputDecoration(
                  hintText: 'Search conversations…',
                  hintStyle: const TextStyle(color: Colors.white54),
                  filled: true,
                  fillColor: Colors.white.withValues(alpha: 0.08),
                  prefixIcon: const Icon(Icons.search, color: Colors.white70),
                  border: OutlineInputBorder(
                    borderRadius: BorderRadius.circular(999),
                    borderSide: BorderSide(color: Colors.white.withValues(alpha: 0.14)),
                  ),
                  enabledBorder: OutlineInputBorder(
                    borderRadius: BorderRadius.circular(999),
                    borderSide: BorderSide(color: Colors.white.withValues(alpha: 0.14)),
                  ),
                  suffixIcon: _query.isEmpty
                      ? null
                      : IconButton(
                          tooltip: 'Clear search',
                          icon: const Icon(Icons.close, color: Colors.white70),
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
                      padding: const EdgeInsets.fromLTRB(4, 10, 4, 8),
                      child: Text(
                        entry.key,
                        style: const TextStyle(
                          fontWeight: FontWeight.w700,
                          fontSize: 12.5,
                          color: Colors.white60,
                        ),
                      ),
                    ),
                    for (var i = 0; i < entry.value.length; i++)
                      Padding(
                        padding: const EdgeInsets.only(bottom: 10),
                        child: Container(
                          decoration: BoxDecoration(
                            color: const Color(0xFF1A2256).withValues(alpha: 0.78),
                            borderRadius: BorderRadius.circular(18),
                            border: Border.all(
                              color: '${entry.value[i]['id']}' == widget.activeSessionId
                                  ? const Color(0xFF60A5FA)
                                  : Colors.white.withValues(alpha: 0.12),
                            ),
                          ),
                          child: ListTile(
                            shape: RoundedRectangleBorder(
                              borderRadius: BorderRadius.circular(18),
                            ),
                            leading: Container(
                              width: 40,
                              height: 40,
                              decoration: BoxDecoration(
                                shape: BoxShape.circle,
                                color: chipColors[i % chipColors.length],
                              ),
                              child: const Icon(Icons.chat_bubble_rounded, color: Colors.white, size: 19),
                            ),
                            title: Text(
                              '${entry.value[i]['title'] ?? 'New Session'}',
                              maxLines: 1,
                              overflow: TextOverflow.ellipsis,
                              style: const TextStyle(color: Colors.white, fontWeight: FontWeight.w600),
                            ),
                            subtitle: Text(
                              '${entry.value[i]['active_model'] ?? ''}',
                              style: const TextStyle(fontSize: 12, color: Colors.white60),
                            ),
                            trailing: PopupMenuButton<String>(
                              tooltip: 'Conversation options',
                              icon: const Icon(Icons.chevron_right_rounded, color: Colors.white70),
                              onSelected: (val) {
                                if (val == 'open') widget.onSelectSession('${entry.value[i]['id']}');
                                if (val == 'delete') _deleteSession(entry.value[i]);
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
                            onTap: () => widget.onSelectSession('${entry.value[i]['id']}'),
                          ),
                        ),
                      ),
                  ],
            ],
          ),
        ),
      ),
    );
  }
}
