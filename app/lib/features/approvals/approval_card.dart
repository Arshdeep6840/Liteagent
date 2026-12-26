import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

class ApprovalCard extends StatefulWidget {
  final Map<String, dynamic> approval;
  final Future<void> Function(
    String decision,
    Map<String, dynamic>? modifiedArgs, {
    String? rememberMode,
  }) onDecide;

  const ApprovalCard({super.key, required this.approval, required this.onDecide});

  @override
  State<ApprovalCard> createState() => _ApprovalCardState();
}

class _ApprovalCardState extends State<ApprovalCard> {
  late final String _prettyArgs;
  Timer? _timer;
  Duration _remaining = Duration.zero;
  bool _submitting = false;
  String _rememberMode = '';

  @override
  void initState() {
    super.initState();
    _prettyArgs = const JsonEncoder.withIndent('  ').convert(widget.approval['args'] ?? {});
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
    super.dispose();
  }

  Future<void> _submit(String decision) async {
    if (_submitting) return;
    setState(() => _submitting = true);
    HapticFeedback.lightImpact();
    try {
      await widget.onDecide(
        decision,
        null,
        rememberMode: _rememberMode.isEmpty ? null : _rememberMode,
      );
    } catch (_) {
      // Parent handles dismissal & error notification.
    } finally {
      if (mounted) setState(() => _submitting = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final mins = _remaining.inMinutes.remainder(60).toString().padLeft(2, '0');
    final secs = _remaining.inSeconds.remainder(60).toString().padLeft(2, '0');
    final tier = (widget.approval['risk_tier'] as num?)?.toInt() ?? 1;
    final sensitive = widget.approval['sensitive_safeguard'] == true;
    final category = widget.approval['category']?.toString() ?? '';
    final server = widget.approval['server_name']?.toString() ?? '';
    final target = widget.approval['target_resource']?.toString() ?? '';
    final consequences = widget.approval['consequences']?.toString() ?? '';
    final borderColor = (tier >= 2 || sensitive) ? Colors.redAccent : Colors.amber;
    return Card(
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(14),
        side: BorderSide(color: borderColor, width: 1.3),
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
                    'Approval: ${widget.approval['tool_name']} (Tier $tier)',
                    style: const TextStyle(fontWeight: FontWeight.bold),
                    overflow: TextOverflow.ellipsis,
                  ),
                ),
                Chip(
                  visualDensity: VisualDensity.compact,
                  label: Text('$mins:$secs', style: const TextStyle(fontSize: 12)),
                ),
              ],
            ),
            if (sensitive) ...[
              const SizedBox(height: 4),
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                decoration: BoxDecoration(
                  color: Colors.amber.withValues(alpha: 0.18),
                  borderRadius: BorderRadius.circular(999),
                  border: Border.all(color: Colors.amber.withValues(alpha: 0.5)),
                ),
                child: const Text(
                  'Sensitive safeguard — approval required',
                  style: TextStyle(fontSize: 11, color: Colors.amber, fontWeight: FontWeight.w600),
                ),
              ),
            ],
            if (category.isNotEmpty || target.isNotEmpty || consequences.isNotEmpty) ...[
              const SizedBox(height: 8),
              if (category.isNotEmpty)
                Text(
                  'Category: $category${server.isNotEmpty ? ' • $server' : ''}',
                  style: const TextStyle(fontSize: 12),
                ),
              if (target.isNotEmpty)
                Text(
                  'Target: $target',
                  style: const TextStyle(fontSize: 12, fontFamily: 'monospace'),
                ),
              if (consequences.isNotEmpty)
                Text('Impact: $consequences', style: const TextStyle(fontSize: 12)),
            ],
            const SizedBox(height: 8),
            ConstrainedBox(
              constraints: const BoxConstraints(maxHeight: 130),
              child: Container(
                width: double.infinity,
                padding: const EdgeInsets.all(10),
                decoration: BoxDecoration(
                  color: Colors.black26,
                  borderRadius: BorderRadius.circular(10),
                ),
                child: SingleChildScrollView(
                  child: SelectableText(
                    _prettyArgs,
                    style: const TextStyle(fontFamily: 'monospace', fontSize: 12.5),
                  ),
                ),
              ),
            ),
            const SizedBox(height: 10),
            DropdownButtonFormField<String>(
              initialValue: _rememberMode,
              isDense: true,
              isExpanded: true,
              decoration: InputDecoration(
                contentPadding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
                border: OutlineInputBorder(borderRadius: BorderRadius.circular(10)),
              ),
              items: const [
                DropdownMenuItem(value: '', child: Text('This time only (Ask again)')),
                DropdownMenuItem(value: 'always_allow', child: Text('Remember: Always Allow')),
                DropdownMenuItem(value: 'ask_me', child: Text('Remember: Ask Me')),
                DropdownMenuItem(value: 'always_reject', child: Text('Remember: Always Reject')),
              ],
              onChanged: _submitting ? null : (v) => setState(() => _rememberMode = v ?? ''),
            ),
            const SizedBox(height: 10),
            Row(
              mainAxisAlignment: MainAxisAlignment.end,
              children: [
                OutlinedButton.icon(
                  onPressed: _submitting ? null : () => _submit('reject'),
                  style: OutlinedButton.styleFrom(
                    foregroundColor: Colors.redAccent,
                    minimumSize: const Size(0, 42),
                  ),
                  icon: const Icon(Icons.close_rounded, size: 18),
                  label: const Text('Reject'),
                ),
                const SizedBox(width: 10),
                FilledButton.icon(
                  onPressed: _submitting ? null : () => _submit('approve'),
                  style: FilledButton.styleFrom(minimumSize: const Size(0, 42)),
                  icon: _submitting
                      ? const SizedBox(
                          width: 15,
                          height: 15,
                          child: CircularProgressIndicator(strokeWidth: 2, color: Colors.white),
                        )
                      : const Icon(Icons.check_rounded, size: 18),
                  label: Text(
                    _rememberMode == 'always_allow' ? 'Approve & Remember' : 'Approve Once',
                  ),
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }
}
