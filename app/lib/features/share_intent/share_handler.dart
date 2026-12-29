import 'dart:convert';
import 'dart:typed_data';

import 'package:flutter/material.dart';

import '../../core/api_client.dart';
import '../offline/task_queue.dart';

enum SharedItemKind { text, url, image, pdf }

class SharedPayload {
  final SharedItemKind kind;
  final String label;
  final String? text;
  final Uint8List? bytes;

  const SharedPayload({
    required this.kind,
    required this.label,
    this.text,
    this.bytes,
  });
}

/// Handles OS share-sheet payloads (text, URLs, images, PDFs) with two actions:
/// Send to Chat (or Offline Queue) or Index to Knowledge Base.
class ShareIntentSheet extends StatelessWidget {
  final SharedPayload payload;
  final LiteAgentApiClient apiClient;
  final OfflineTaskQueue? taskQueue;
  final bool isOnline;
  final void Function(String prompt, List<String> imagesB64) onSendToChat;

  const ShareIntentSheet({
    super.key,
    required this.payload,
    required this.apiClient,
    required this.onSendToChat,
    this.taskQueue,
    this.isOnline = true,
  });

  Future<void> _sendToChat(BuildContext context) async {
    if (!isOnline && taskQueue != null) {
      await taskQueue!.enqueue(prompt: payload.text ?? 'Shared ${payload.label}');
      if (context.mounted) {
        final nav = Navigator.of(context);
        if (nav.canPop()) nav.pop('queued');
      }
      return;
    }
    final imgs = <String>[];
    if (payload.kind == SharedItemKind.image && payload.bytes != null) {
      imgs.add(base64Encode(payload.bytes!));
    }
    onSendToChat(payload.text ?? 'Analyze ${payload.label}', imgs);
    if (context.mounted) {
      final nav = Navigator.of(context);
      if (nav.canPop()) nav.pop('chat');
    }
  }

  Future<void> _indexToKnowledge(BuildContext context) async {
    final bytes = payload.bytes ?? Uint8List.fromList(utf8.encode(payload.text ?? payload.label));
    await apiClient.ingestFileBytes(filename: payload.label, bytes: bytes);
    if (context.mounted) {
      final nav = Navigator.of(context);
      if (nav.canPop()) nav.pop('rag');
    }
  }

  @override
  Widget build(BuildContext context) {
    return Card(
      margin: const EdgeInsets.all(16),
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              'Shared ${payload.kind.name.toUpperCase()}: ${payload.label}',
              style: const TextStyle(fontWeight: FontWeight.bold),
            ),
            const SizedBox(height: 12),
            Wrap(
              spacing: 8,
              children: [
                FilledButton.icon(
                  onPressed: () => _sendToChat(context),
                  icon: const Icon(Icons.chat_outlined),
                  label: Text(isOnline ? 'Send to Chat' : 'Queue for Hub'),
                ),
                OutlinedButton.icon(
                  onPressed: () => _indexToKnowledge(context),
                  icon: const Icon(Icons.folder_outlined),
                  label: const Text('Index to Knowledge Base'),
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }
}
