import 'dart:async';

import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';

import '../../core/api_client.dart';
import '../../core/theme.dart';
import '../common/glass_orb.dart';
import '../common/ui_components.dart';

class KnowledgeDrawer extends StatefulWidget {
  final LiteAgentApiClient apiClient;

  const KnowledgeDrawer({super.key, required this.apiClient});

  @override
  State<KnowledgeDrawer> createState() => _KnowledgeDrawerState();
}

class _KnowledgeDrawerState extends State<KnowledgeDrawer> {
  List<Map<String, dynamic>> _docs = [];
  bool _loading = true;
  bool _uploading = false;
  String? _error;
  Timer? _pollTimer;

  @override
  void initState() {
    super.initState();
    _refresh();
  }

  Future<void> _refresh() async {
    if (mounted) {
      setState(() {
        _loading = _docs.isEmpty;
        _error = null;
      });
    }
    try {
      final docs = await widget.apiClient.listDocs();
      if (!mounted) return;
      setState(() => _docs = docs);
      final hasInFlight = docs.any(
        (d) => d['status'] == 'pending' || d['status'] == 'indexing',
      );
      if (hasInFlight && _pollTimer == null) {
        _pollTimer = Timer.periodic(const Duration(seconds: 3), (_) => _refresh());
      } else if (!hasInFlight) {
        _pollTimer?.cancel();
        _pollTimer = null;
      }
    } catch (e) {
      if (mounted) setState(() => _error = 'Failed to load documents: $e');
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  Future<void> _upload() async {
    final res = await FilePicker.platform.pickFiles(withData: true);
    if (res == null || res.files.isEmpty || res.files.first.bytes == null) return;
    final f = res.files.first;
    setState(() {
      _uploading = true;
      _error = null;
    });
    try {
      await widget.apiClient.ingestFileBytes(filename: f.name, bytes: f.bytes!);
      await _refresh();
    } catch (e) {
      if (mounted) setState(() => _error = 'Upload failed: $e');
    } finally {
      if (mounted) setState(() => _uploading = false);
    }
  }

  @override
  void dispose() {
    _pollTimer?.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return LiteAgentAtmosphericBackdrop(
      glowCenter: const Alignment(0.25, -0.85),
      child: Scaffold(
        backgroundColor: Colors.transparent,
        appBar: AppBar(
          title: const Text('Knowledge (RAG)'),
          actions: [
            IconButton(
              tooltip: 'Refresh documents',
              icon: const Icon(Icons.refresh),
              onPressed: _refresh,
            ),
          ],
        ),
        body: Padding(
        padding: const EdgeInsets.all(LiteAgentTokens.lg),
        child: Column(
          children: [
            SizedBox(
              width: double.infinity,
              child: FilledButton.icon(
                onPressed: _uploading ? null : _upload,
                icon: _uploading
                    ? const SizedBox(
                        width: 16,
                        height: 16,
                        child: CircularProgressIndicator(strokeWidth: 2),
                      )
                    : const Icon(Icons.upload_file),
                label: Text(_uploading ? 'Uploading…' : 'Upload Document'),
              ),
            ),
            if (_error != null) ...[
              const SizedBox(height: LiteAgentTokens.md),
              ErrorBannerView(message: _error!, onRetry: _refresh),
            ],
            const SizedBox(height: LiteAgentTokens.md),
            Expanded(
              child: _loading
                  ? const Center(child: CircularProgressIndicator())
                  : _docs.isEmpty
                      ? const EmptyStateView(
                          icon: Icons.description_outlined,
                          title: 'No indexed documents',
                          subtitle: 'Upload PDF, Markdown, or text files to enable grounded answers.',
                        )
                      : ListView.separated(
                          itemCount: _docs.length,
                          separatorBuilder: (_, __) => const SizedBox(height: 8),
                          itemBuilder: (_, idx) {
                            final doc = _docs[idx];
                            final status = '${doc['status']}';
                            final statusColor = status == 'ready'
                                ? LiteAgentTokens.success
                                : (status == 'failed'
                                    ? LiteAgentTokens.danger
                                    : LiteAgentTokens.warning);
                            return Card(
                              child: ListTile(
                                leading: Icon(Icons.description_outlined, color: statusColor),
                                title: Text(
                                  '${doc['source_path']}',
                                  maxLines: 1,
                                  overflow: TextOverflow.ellipsis,
                                ),
                                subtitle: Text('${doc['chunk_count']} chunks • $status'),
                                trailing: IconButton(
                                  tooltip: 'Delete document',
                                  icon: const Icon(Icons.delete_outline),
                                  onPressed: () async {
                                    try {
                                      await widget.apiClient.deleteDoc('${doc['id']}');
                                      await _refresh();
                                    } catch (e) {
                                      if (mounted) {
                                        setState(() => _error = 'Delete failed: $e');
                                      }
                                    }
                                  },
                                ),
                              ),
                            );
                          },
                        ),
            ),
          ],
        ),
      ),
      ),
    );
  }
}
