import 'dart:async';

import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';

import '../../core/api_client.dart';

class KnowledgeDrawer extends StatefulWidget {
  final LiteAgentApiClient apiClient;

  const KnowledgeDrawer({super.key, required this.apiClient});

  @override
  State<KnowledgeDrawer> createState() => _KnowledgeDrawerState();
}

class _KnowledgeDrawerState extends State<KnowledgeDrawer> {
  List<Map<String, dynamic>> _docs = [];
  bool _loading = true;
  Timer? _pollTimer;

  @override
  void initState() {
    super.initState();
    _refresh();
  }

  Future<void> _refresh() async {
    if (mounted) setState(() => _loading = _docs.isEmpty);
    try {
      final docs = await widget.apiClient.listDocs();
      if (!mounted) return;
      setState(() => _docs = docs);
      final hasInFlight = docs.any(
        (d) => d['status'] == 'pending' || d['status'] == 'indexing',
      );
      if (hasInFlight && _pollTimer == null) {
        _pollTimer = Timer.periodic(const Duration(seconds: 2), (_) => _refresh());
      } else if (!hasInFlight) {
        _pollTimer?.cancel();
        _pollTimer = null;
      }
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  Future<void> _upload() async {
    final res = await FilePicker.platform.pickFiles(withData: true);
    if (res == null || res.files.isEmpty || res.files.first.bytes == null) return;
    final f = res.files.first;
    await widget.apiClient.ingestFileBytes(filename: f.name, bytes: f.bytes!);
    await _refresh();
  }

  @override
  void dispose() {
    _pollTimer?.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('Knowledge (RAG)')),
      body: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(
          children: [
            FilledButton.icon(
              onPressed: _upload,
              icon: const Icon(Icons.upload_file),
              label: const Text('Upload Document'),
            ),
            const SizedBox(height: 12),
            Expanded(
              child: _loading
                  ? const Center(child: CircularProgressIndicator())
                  : ListView.builder(
                      itemCount: _docs.length,
                      itemBuilder: (_, idx) {
                        final doc = _docs[idx];
                        return ListTile(
                          title: Text('${doc['source_path']}'),
                          subtitle: Text('${doc['chunk_count']} chunks • ${doc['status']}'),
                          trailing: IconButton(
                            icon: const Icon(Icons.delete_outline),
                            onPressed: () async {
                              await widget.apiClient.deleteDoc('${doc['id']}');
                              await _refresh();
                            },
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
