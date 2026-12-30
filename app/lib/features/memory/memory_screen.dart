import 'package:flutter/material.dart';

import '../../core/api_client.dart';
import '../../core/theme.dart';
import '../common/glass_orb.dart';
import '../common/ui_components.dart';

class MemoryScreen extends StatefulWidget {
  final LiteAgentApiClient apiClient;

  const MemoryScreen({super.key, required this.apiClient});

  @override
  State<MemoryScreen> createState() => _MemoryScreenState();
}

class _MemoryScreenState extends State<MemoryScreen> {
  static const _categories = ['all', 'preference', 'project', 'fact', 'workflow'];

  List<Map<String, dynamic>> _memories = [];
  String _selectedCategory = 'all';
  bool _loading = true;
  String? _error;

  @override
  void initState() {
    super.initState();
    _refresh();
  }

  Future<void> _refresh() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final rows = await widget.apiClient.listMemories(
        category: _selectedCategory == 'all' ? null : _selectedCategory,
      );
      if (mounted) setState(() => _memories = rows);
    } catch (e) {
      if (mounted) setState(() => _error = 'Failed to load memories: $e');
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  Future<void> _openAddOrEditDialog({Map<String, dynamic>? existing}) async {
    final ctrl = TextEditingController(text: existing?['content']?.toString() ?? '');
    var category = existing?['category']?.toString() ?? 'preference';
    final saved = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text(existing == null ? 'Add Memory' : 'Edit Memory'),
        content: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            DropdownButtonFormField<String>(
              initialValue: category,
              decoration: const InputDecoration(labelText: 'Category'),
              items: const ['preference', 'project', 'fact', 'workflow']
                  .map((c) => DropdownMenuItem(value: c, child: Text(c)))
                  .toList(),
              onChanged: (v) {
                if (v != null) category = v;
              },
            ),
            const SizedBox(height: LiteAgentTokens.md),
            TextField(
              controller: ctrl,
              maxLines: 3,
              decoration: const InputDecoration(labelText: 'Memory detail'),
            ),
          ],
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Save')),
        ],
      ),
    );
    if (saved == true && ctrl.text.trim().isNotEmpty) {
      try {
        if (existing == null) {
          await widget.apiClient.createMemory(category: category, content: ctrl.text.trim());
        } else {
          await widget.apiClient.updateMemory(
            existing['id'] as int,
            category: category,
            content: ctrl.text.trim(),
          );
        }
        await _refresh();
      } catch (e) {
        if (mounted) setState(() => _error = 'Save failed: $e');
      }
    }
    ctrl.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return LiteAgentAtmosphericBackdrop(
      glowCenter: const Alignment(0.25, -0.85),
      child: Scaffold(
        backgroundColor: Colors.transparent,
        appBar: AppBar(
          title: const Text('Long-Term Memory'),
          actions: [
            IconButton(
              tooltip: 'Add memory',
              icon: const Icon(Icons.add),
              onPressed: () => _openAddOrEditDialog(),
            ),
          ],
        ),
        body: Column(
        children: [
          SingleChildScrollView(
            scrollDirection: Axis.horizontal,
            padding: const EdgeInsets.symmetric(
              horizontal: LiteAgentTokens.lg,
              vertical: LiteAgentTokens.sm,
            ),
            child: Row(
              children: _categories
                  .map(
                    (cat) => Padding(
                      padding: const EdgeInsets.only(right: 8),
                      child: ChoiceChip(
                        label: Text(cat),
                        selected: _selectedCategory == cat,
                        onSelected: (_) {
                          setState(() => _selectedCategory = cat);
                          _refresh();
                        },
                      ),
                    ),
                  )
                  .toList(),
            ),
          ),
          if (_error != null)
            Padding(
              padding: const EdgeInsets.symmetric(horizontal: LiteAgentTokens.lg),
              child: ErrorBannerView(message: _error!, onRetry: _refresh),
            ),
          Expanded(
            child: _loading
                ? const Center(child: CircularProgressIndicator())
                : _memories.isEmpty
                    ? EmptyStateView(
                        icon: Icons.psychology_outlined,
                        title: 'No memories saved',
                        subtitle: 'Store preferences, project context, or recurring workflows.',
                        action: FilledButton.icon(
                          onPressed: () => _openAddOrEditDialog(),
                          icon: const Icon(Icons.add, size: 18),
                          label: const Text('Add Memory'),
                        ),
                      )
                    : ListView.separated(
                        padding: const EdgeInsets.all(LiteAgentTokens.lg),
                        itemCount: _memories.length,
                        separatorBuilder: (_, __) => const SizedBox(height: 8),
                        itemBuilder: (_, idx) {
                          final mem = _memories[idx];
                          final pinned = mem['pinned'] == true;
                          return Card(
                            child: ListTile(
                              title: Text('${mem['content']}'),
                              subtitle: Text('${mem['category']}'),
                              trailing: Row(
                                mainAxisSize: MainAxisSize.min,
                                children: [
                                  IconButton(
                                    tooltip: pinned ? 'Unpin' : 'Pin',
                                    icon: Icon(
                                      pinned ? Icons.push_pin : Icons.push_pin_outlined,
                                      color: pinned ? LiteAgentTokens.accent : null,
                                    ),
                                    onPressed: () async {
                                      try {
                                        await widget.apiClient.updateMemory(
                                          mem['id'] as int,
                                          pinned: !pinned,
                                        );
                                        await _refresh();
                                      } catch (e) {
                                        if (mounted) {
                                          setState(() => _error = 'Update failed: $e');
                                        }
                                      }
                                    },
                                  ),
                                  IconButton(
                                    tooltip: 'Edit',
                                    icon: const Icon(Icons.edit_outlined),
                                    onPressed: () => _openAddOrEditDialog(existing: mem),
                                  ),
                                  IconButton(
                                    tooltip: 'Delete',
                                    icon: const Icon(Icons.delete_outline),
                                    onPressed: () async {
                                      try {
                                        await widget.apiClient.deleteMemory(mem['id'] as int);
                                        await _refresh();
                                      } catch (e) {
                                        if (mounted) {
                                          setState(() => _error = 'Delete failed: $e');
                                        }
                                      }
                                    },
                                  ),
                                ],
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
  }
}
