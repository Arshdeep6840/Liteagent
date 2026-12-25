import 'package:flutter/material.dart';

import '../../core/api_client.dart';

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

  @override
  void initState() {
    super.initState();
    _refresh();
  }

  Future<void> _refresh() async {
    setState(() => _loading = true);
    try {
      final rows = await widget.apiClient.listMemories(
        category: _selectedCategory == 'all' ? null : _selectedCategory,
      );
      if (mounted) setState(() => _memories = rows);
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
              value: category,
              items: const ['preference', 'project', 'fact', 'workflow']
                  .map((c) => DropdownMenuItem(value: c, child: Text(c)))
                  .toList(),
              onChanged: (v) {
                if (v != null) category = v;
              },
            ),
            const SizedBox(height: 8),
            TextField(controller: ctrl, maxLines: 3),
          ],
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Save')),
        ],
      ),
    );
    if (saved == true && ctrl.text.trim().isNotEmpty) {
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
    }
    ctrl.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: const Text('Long-Term Memory'),
        actions: [
          IconButton(
            icon: const Icon(Icons.add),
            onPressed: () => _openAddOrEditDialog(),
          ),
        ],
      ),
      body: Column(
        children: [
          SingleChildScrollView(
            scrollDirection: Axis.horizontal,
            padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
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
          Expanded(
            child: _loading
                ? const Center(child: CircularProgressIndicator())
                : ListView.builder(
                    itemCount: _memories.length,
                    itemBuilder: (_, idx) {
                      final mem = _memories[idx];
                      final pinned = mem['pinned'] == true;
                      return ListTile(
                        title: Text('${mem['content']}'),
                        subtitle: Text('${mem['category']}'),
                        trailing: Row(
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            IconButton(
                              icon: Icon(pinned ? Icons.push_pin : Icons.push_pin_outlined),
                              onPressed: () async {
                                await widget.apiClient.updateMemory(
                                  mem['id'] as int,
                                  pinned: !pinned,
                                );
                                await _refresh();
                              },
                            ),
                            IconButton(
                              icon: const Icon(Icons.edit_outlined),
                              onPressed: () => _openAddOrEditDialog(existing: mem),
                            ),
                            IconButton(
                              icon: const Icon(Icons.delete_outline),
                              onPressed: () async {
                                await widget.apiClient.deleteMemory(mem['id'] as int);
                                await _refresh();
                              },
                            ),
                          ],
                        ),
                      );
                    },
                  ),
          ),
        ],
      ),
    );
  }
}
