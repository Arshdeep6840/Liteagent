import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';

class ApprovalCard extends StatefulWidget {
  final Map<String, dynamic> approval;
  final Future<void> Function(String decision, Map<String, dynamic>? modifiedArgs) onDecide;

  const ApprovalCard({super.key, required this.approval, required this.onDecide});

  @override
  State<ApprovalCard> createState() => _ApprovalCardState();
}

class _ApprovalCardState extends State<ApprovalCard> {
  late final TextEditingController _argsCtrl;
  Timer? _timer;
  Duration _remaining = Duration.zero;
  bool _submitting = false;

  @override
  void initState() {
    super.initState();
    _argsCtrl = TextEditingController(
      text: const JsonEncoder.withIndent('  ').convert(widget.approval['args'] ?? {}),
    );
    _tick();
    _timer = Timer.periodic(const Duration(seconds: 1), (_) => _tick());
  }

  void _tick() {
    final expiresAt = DateTime.tryParse(widget.approval['expires_at']?.toString() ?? '');
    if (expiresAt == null) return;
    final diff = expiresAt.toUtc().difference(DateTime.now().toUtc());
    if (mounted) {
      setState(() => _remaining = diff.isNegative ? Duration.zero : diff);
    }
  }

  @override
  void dispose() {
    _timer?.cancel();
    _argsCtrl.dispose();
    super.dispose();
  }

  Future<void> _submit(String decision) async {
    setState(() => _submitting = true);
    try {
      Map<String, dynamic>? modified;
      if (decision == 'modify') {
        modified = jsonDecode(_argsCtrl.text) as Map<String, dynamic>;
      }
      await widget.onDecide(decision, modified);
    } finally {
      if (mounted) setState(() => _submitting = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final mins = _remaining.inMinutes.remainder(60).toString().padLeft(2, '0');
    final secs = _remaining.inSeconds.remainder(60).toString().padLeft(2, '0');
    final tier = (widget.approval['risk_tier'] as num?)?.toInt() ?? 1;
    final borderColor = tier >= 2 ? Colors.redAccent : Colors.amber;
    return Card(
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(12),
        side: BorderSide(color: borderColor, width: 1.2),
      ),
      child: Padding(
        padding: const EdgeInsets.all(14),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                Icon(Icons.shield_outlined, color: borderColor, size: 18),
                const SizedBox(width: 8),
                Expanded(
                  child: Text(
                    'HITL Approval: ${widget.approval['tool_name']} (Tier $tier)',
                    style: const TextStyle(fontWeight: FontWeight.bold),
                  ),
                ),
                Chip(
                  visualDensity: VisualDensity.compact,
                  label: Text('$mins:$secs'),
                ),
              ],
            ),
            const SizedBox(height: 8),
            TextField(
              controller: _argsCtrl,
              maxLines: 4,
              style: const TextStyle(fontFamily: 'monospace', fontSize: 13),
            ),
            const SizedBox(height: 8),
            Wrap(
              spacing: 8,
              children: [
                OutlinedButton(
                  onPressed: _submitting ? null : () => _submit('reject'),
                  child: const Text('Reject'),
                ),
                OutlinedButton(
                  onPressed: _submitting ? null : () => _submit('modify'),
                  child: const Text('Edit & Approve'),
                ),
                FilledButton(
                  onPressed: _submitting ? null : () => _submit('approve'),
                  child: const Text('Approve'),
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }
}
