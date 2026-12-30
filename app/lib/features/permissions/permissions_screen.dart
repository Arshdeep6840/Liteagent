import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../../core/api_client.dart';
import '../common/glass_orb.dart';

class PermissionsScreen extends StatefulWidget {
  final LiteAgentApiClient apiClient;

  const PermissionsScreen({super.key, required this.apiClient});

  @override
  State<PermissionsScreen> createState() => _PermissionsScreenState();
}

class _PermissionsScreenState extends State<PermissionsScreen> {
  final TextEditingController _searchCtrl = TextEditingController();
  bool _loading = true;
  String? _error;
  bool _toolsDisabled = false;
  bool _emergencyStopped = false;
  int _pendingCount = 0;
  List<String> _categories = const [];
  Map<String, String> _categoryDefaults = {};
  List<Map<String, dynamic>> _tools = [];
  List<Map<String, dynamic>> _audit = [];
  bool _showAudit = false;

  String _catFilter = 'all';
  String _modeFilter = 'all';
  final Set<String> _pendingTools = {};
  final Set<String> _pendingCats = {};

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    _searchCtrl.dispose();
    super.dispose();
  }

  Future<void> _load({bool silent = false}) async {
    if (!silent && mounted) {
      setState(() {
        _loading = true;
        _error = null;
      });
    }
    try {
      final data = await widget.apiClient.getPermissions();
      final audit = _showAudit ? await widget.apiClient.getPermissionAudit() : null;
      if (!mounted) return;
      setState(() {
        _toolsDisabled = data['tools_disabled'] == true;
        _emergencyStopped = data['emergency_stopped'] == true;
        _pendingCount = (data['active_pending_count'] as num?)?.toInt() ?? 0;
        _categories = (data['categories'] as List? ?? const []).map((e) => '$e').toList();
        _categoryDefaults = (data['category_defaults'] as Map? ?? const {}).map(
          (k, v) => MapEntry('$k', '$v'),
        );
        _tools = (data['tools'] as List? ?? const [])
            .map((e) => Map<String, dynamic>.from(e as Map))
            .toList();
        if (audit != null) _audit = audit;
        _loading = false;
        _error = null;
      });
    } catch (e) {
      if (!mounted) return;
      if (_tools.isEmpty) {
        setState(() {
          _error = '$e';
          _loading = false;
        });
      } else {
        _snack('Sync failed: $e', isError: true);
      }
    }
  }

  void _snack(String msg, {bool isError = false}) {
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(
        content: Text(msg),
        backgroundColor: isError ? Colors.red.shade800 : null,
        duration: const Duration(seconds: 2),
      ),
    );
  }

  Future<void> _setToolMode(Map<String, dynamic> tool, String nextMode) async {
    final name = '${tool['name']}';
    if (_pendingTools.contains(name) || tool['effective_mode'] == nextMode) return;
    final prevEff = tool['effective_mode'];
    final prevOv = tool['override_mode'];
    final prevSrc = tool['source'];

    HapticFeedback.selectionClick();
    setState(() {
      _pendingTools.add(name);
      tool['effective_mode'] = nextMode;
      tool['override_mode'] = nextMode;
      tool['source'] = 'tool_override';
    });

    try {
      await widget.apiClient.setToolPermission(toolName: name, mode: nextMode);
      if (!mounted) return;
      setState(() => _pendingTools.remove(name));
      _snack('$name → ${nextMode.replaceAll('_', ' ')}');
      if (_showAudit) {
        final a = await widget.apiClient.getPermissionAudit();
        if (mounted) setState(() => _audit = a);
      }
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _pendingTools.remove(name);
        tool['effective_mode'] = prevEff;
        tool['override_mode'] = prevOv;
        tool['source'] = prevSrc;
      });
      _snack('Failed to save $name: $e', isError: true);
    }
  }

  Future<void> _setCategoryMode(String cat, String nextMode) async {
    if (_pendingCats.contains(cat)) return;
    final prevDefault = _categoryDefaults[cat];
    final prevTools = <Map<String, dynamic>>[];

    HapticFeedback.selectionClick();
    setState(() {
      _pendingCats.add(cat);
      _categoryDefaults[cat] = nextMode;
      for (final t in _tools) {
        if (t['category'] == cat && t['source'] != 'tool_override') {
          prevTools.add({
            'ref': t,
            'eff': t['effective_mode'],
            'src': t['source'],
          });
          t['effective_mode'] = nextMode;
          t['source'] = 'category_default';
        }
      }
    });

    try {
      await widget.apiClient.setCategoryPermission(category: cat, mode: nextMode);
      if (!mounted) return;
      setState(() => _pendingCats.remove(cat));
      _snack('$cat default → ${nextMode.replaceAll('_', ' ')}');
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _pendingCats.remove(cat);
        if (prevDefault != null) {
          _categoryDefaults[cat] = prevDefault;
        } else {
          _categoryDefaults.remove(cat);
        }
        for (final item in prevTools) {
          final ref = item['ref'] as Map<String, dynamic>;
          ref['effective_mode'] = item['eff'];
          ref['source'] = item['src'];
        }
      });
      _snack('Failed to save $cat: $e', isError: true);
    }
  }

  Future<void> _toggleDisableAll() async {
    final prev = _toolsDisabled;
    final next = !prev;
    setState(() => _toolsDisabled = next);
    try {
      await widget.apiClient.setDisableAllTools(next);
      _snack(next ? 'All tool execution disabled' : 'Tool execution re-enabled', isError: next);
    } catch (e) {
      if (!mounted) return;
      setState(() => _toolsDisabled = prev);
      _snack('Failed: $e', isError: true);
    }
  }

  Future<void> _runBulk(String action, String label) async {
    final confirmMsg = switch (action) {
      'allow_all' =>
        'Allow all tools automatically? Sensitive destructive/credential operations will still ask for approval.',
      'reject_all' => 'Block ALL tools with Always Reject?',
      'revoke_all' => 'Revoke all saved permissions and set every tool to Ask Me?',
      _ => 'Apply "$label" to all tools?',
    };
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text(label),
        content: Text(confirmMsg),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Confirm')),
        ],
      ),
    );
    if (ok != true) return;
    try {
      await widget.apiClient.bulkPermissions(action);
      _snack('Applied $label');
      await _load(silent: true);
    } catch (e) {
      _snack('Failed: $e', isError: true);
    }
  }

  List<Map<String, dynamic>> get _filteredTools {
    final q = _searchCtrl.text.trim().toLowerCase();
    return _tools.where((t) {
      if (_catFilter != 'all' && t['category'] != _catFilter) return false;
      if (_modeFilter != 'all' && t['effective_mode'] != _modeFilter) return false;
      if (q.isNotEmpty) {
        final hay =
            '${t['name']} ${t['description']} ${t['server_name']} ${t['category']}'.toLowerCase();
        if (!hay.contains(q)) return false;
      }
      return true;
    }).toList();
  }

  Color _tierColor(int tier) => switch (tier) {
        >= 2 => Colors.redAccent,
        1 => Colors.amber,
        _ => Colors.green,
      };

  @override
  Widget build(BuildContext context) {
    final cs = Theme.of(context).colorScheme;
    final filtered = _filteredTools;
    final grouped = <String, List<Map<String, dynamic>>>{};
    for (final c in _categories) {
      grouped[c] = [];
    }
    for (final t in filtered) {
      final c = '${t['category'] ?? 'Custom Tools'}';
      grouped.putIfAbsent(c, () => []).add(t);
    }

    return LiteAgentAtmosphericBackdrop(
      glowCenter: const Alignment(0.25, -0.85),
      child: Scaffold(
        backgroundColor: Colors.transparent,
        appBar: AppBar(
          title: const Text('Permissions & Approvals'),
          actions: [
            IconButton(
              tooltip: 'Audit Log',
              icon: Icon(_showAudit ? Icons.history_toggle_off : Icons.history_rounded),
              onPressed: () async {
                setState(() => _showAudit = !_showAudit);
                if (_showAudit) {
                  try {
                    final a = await widget.apiClient.getPermissionAudit();
                    if (mounted) setState(() => _audit = a);
                  } catch (_) {}
                }
              },
            ),
            IconButton(
              tooltip: 'Refresh',
              icon: const Icon(Icons.refresh_rounded),
              onPressed: () => _load(silent: true),
            ),
          ],
        ),
        body: _loading
          ? const Center(child: CircularProgressIndicator())
          : _error != null
              ? Center(
                  child: Padding(
                    padding: const EdgeInsets.all(24),
                    child: Column(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        Icon(Icons.error_outline, color: cs.error, size: 36),
                        const SizedBox(height: 8),
                        Text(_error!, textAlign: TextAlign.center),
                        const SizedBox(height: 12),
                        FilledButton(onPressed: _load, child: const Text('Retry')),
                      ],
                    ),
                  ),
                )
              : ListView(
                  padding: const EdgeInsets.all(14),
                  children: [
                    // Emergency / Master Disable Bar
                    Container(
                      padding: const EdgeInsets.all(12),
                      decoration: BoxDecoration(
                        color: _toolsDisabled
                            ? Colors.red.withValues(alpha: 0.14)
                            : cs.surfaceContainerHighest.withValues(alpha: 0.5),
                        borderRadius: BorderRadius.circular(14),
                        border: Border.all(
                          color: _toolsDisabled
                              ? Colors.redAccent.withValues(alpha: 0.5)
                              : cs.outlineVariant,
                        ),
                      ),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text(
                            _toolsDisabled
                                ? 'All tool execution disabled'
                                : 'Tool execution active',
                            style: const TextStyle(fontWeight: FontWeight.bold),
                          ),
                          const SizedBox(height: 2),
                          Text(
                            '${_emergencyStopped ? "Emergency Stop engaged • " : ""}'
                            '$_pendingCount pending approval(s) • Always Reject overrides everything.',
                            style: TextStyle(fontSize: 12, color: cs.onSurfaceVariant),
                          ),
                          const SizedBox(height: 10),
                          Wrap(
                            spacing: 8,
                            runSpacing: 8,
                            children: [
                              FilledButton(
                                style: FilledButton.styleFrom(
                                  backgroundColor: _toolsDisabled ? Colors.green : Colors.redAccent,
                                ),
                                onPressed: _toggleDisableAll,
                                child: Text(_toolsDisabled ? 'Re-enable Tools' : 'Disable All Tools'),
                              ),
                              OutlinedButton(
                                onPressed: () => _runBulk('revoke_all', 'Revoke All'),
                                child: const Text('Revoke All'),
                              ),
                            ],
                          ),
                        ],
                      ),
                    ),
                    const SizedBox(height: 10),
                    // Bulk actions
                    Wrap(
                      spacing: 6,
                      runSpacing: 6,
                      children: [
                        ActionChip(
                          label: const Text('Allow All (Safe)'),
                          onPressed: () => _runBulk('allow_all', 'Allow All (Safe)'),
                        ),
                        ActionChip(
                          label: const Text('Ask for All'),
                          onPressed: () => _runBulk('ask_all', 'Ask for All'),
                        ),
                        ActionChip(
                          label: const Text('Reject All'),
                          onPressed: () => _runBulk('reject_all', 'Reject All'),
                        ),
                        ActionChip(
                          label: const Text('Reset Defaults'),
                          onPressed: () => _runBulk('reset_defaults', 'Reset Defaults'),
                        ),
                      ],
                    ),
                    const SizedBox(height: 10),
                    // Search + Filters
                    TextField(
                      controller: _searchCtrl,
                      decoration: InputDecoration(
                        prefixIcon: const Icon(Icons.search_rounded, size: 18),
                        hintText: 'Search tools, servers, descriptions…',
                        isDense: true,
                        border: OutlineInputBorder(borderRadius: BorderRadius.circular(12)),
                        suffixIcon: _searchCtrl.text.isNotEmpty
                            ? IconButton(
                                icon: const Icon(Icons.clear, size: 18),
                                onPressed: () {
                                  _searchCtrl.clear();
                                  setState(() {});
                                },
                              )
                            : null,
                      ),
                      onChanged: (_) => setState(() {}),
                    ),
                    const SizedBox(height: 8),
                    Row(
                      children: [
                        Expanded(
                          child: DropdownButtonFormField<String>(
                            initialValue: _catFilter,
                            isDense: true,
                            isExpanded: true,
                            decoration: InputDecoration(
                              contentPadding: const EdgeInsets.symmetric(
                                horizontal: 10,
                                vertical: 8,
                              ),
                              border: OutlineInputBorder(borderRadius: BorderRadius.circular(10)),
                            ),
                            items: [
                              const DropdownMenuItem(value: 'all', child: Text('All categories')),
                              for (final c in _categories)
                                DropdownMenuItem(
                                  value: c,
                                  child: Text(c, overflow: TextOverflow.ellipsis),
                                ),
                            ],
                            onChanged: (v) => setState(() => _catFilter = v ?? 'all'),
                          ),
                        ),
                        const SizedBox(width: 8),
                        Expanded(
                          child: DropdownButtonFormField<String>(
                            initialValue: _modeFilter,
                            isDense: true,
                            isExpanded: true,
                            decoration: InputDecoration(
                              contentPadding: const EdgeInsets.symmetric(
                                horizontal: 10,
                                vertical: 8,
                              ),
                              border: OutlineInputBorder(borderRadius: BorderRadius.circular(10)),
                            ),
                            items: const [
                              DropdownMenuItem(value: 'all', child: Text('All modes')),
                              DropdownMenuItem(value: 'always_allow', child: Text('Always Allow')),
                              DropdownMenuItem(value: 'ask_me', child: Text('Ask Me')),
                              DropdownMenuItem(value: 'always_reject', child: Text('Always Reject')),
                            ],
                            onChanged: (v) => setState(() => _modeFilter = v ?? 'all'),
                          ),
                        ),
                      ],
                    ),
                    const SizedBox(height: 12),
                    // Category cards
                    for (final entry in grouped.entries.where((e) => e.value.isNotEmpty))
                      _buildCategoryCard(entry.key, entry.value, cs),
                    if (filtered.isEmpty)
                      const Padding(
                        padding: EdgeInsets.all(24),
                        child: Center(child: Text('No tools match your filters.')),
                      ),
                    if (_showAudit) ...[
                      const SizedBox(height: 12),
                      Card(
                        child: Padding(
                          padding: const EdgeInsets.all(12),
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Text(
                                'Permission Change Audit (${_audit.length})',
                                style: const TextStyle(fontWeight: FontWeight.bold),
                              ),
                              const SizedBox(height: 6),
                              if (_audit.isEmpty)
                                const Text('No permission changes logged yet.')
                              else
                                for (final a in _audit)
                                  Padding(
                                    padding: const EdgeInsets.symmetric(vertical: 4),
                                    child: Row(
                                      children: [
                                        Expanded(
                                          child: Text(
                                            '${a['action']}: ${a['target']}',
                                            style: const TextStyle(
                                              fontFamily: 'monospace',
                                              fontSize: 11.5,
                                            ),
                                            overflow: TextOverflow.ellipsis,
                                          ),
                                        ),
                                        Text(
                                          '${a['new_mode'] ?? 'default'}',
                                          style: TextStyle(
                                            fontSize: 11,
                                            color: cs.onSurfaceVariant,
                                          ),
                                        ),
                                      ],
                                    ),
                                  ),
                            ],
                          ),
                        ),
                      ),
                    ],
                  ],
                ),
      ),
    );
  }

  Widget _buildCategoryCard(String cat, List<Map<String, dynamic>> list, ColorScheme cs) {
    final catDefault = _categoryDefaults[cat];
    final catSaving = _pendingCats.contains(cat);
    return Card(
      margin: const EdgeInsets.only(bottom: 12),
      clipBehavior: Clip.antiAlias,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Container(
            width: double.infinity,
            padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
            color: cs.surfaceContainerHighest.withValues(alpha: 0.45),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  '$cat (${list.length})',
                  style: const TextStyle(fontWeight: FontWeight.bold, fontSize: 13.5),
                ),
                const SizedBox(height: 2),
                Text(
                  "Category default won't overwrite custom per-tool rules",
                  style: TextStyle(fontSize: 11, color: cs.onSurfaceVariant),
                ),
                const SizedBox(height: 8),
                Opacity(
                  opacity: catSaving ? 0.6 : 1.0,
                  child: SegmentedButton<String>(
                    emptySelectionAllowed: true,
                    showSelectedIcon: false,
                    segments: const [
                      ButtonSegment(value: 'always_allow', label: Text('Allow')),
                      ButtonSegment(value: 'ask_me', label: Text('Ask')),
                      ButtonSegment(value: 'always_reject', label: Text('Reject')),
                    ],
                    selected: catDefault != null ? {catDefault} : <String>{},
                    onSelectionChanged: catSaving
                        ? null
                        : (sel) {
                            if (sel.isNotEmpty) _setCategoryMode(cat, sel.first);
                          },
                  ),
                ),
              ],
            ),
          ),
          for (final t in list) _buildToolRow(t, cs),
        ],
      ),
    );
  }

  Widget _buildToolRow(Map<String, dynamic> t, ColorScheme cs) {
    final name = '${t['name']}';
    final tier = (t['risk_tier'] as num?)?.toInt() ?? 0;
    final mode = '${t['effective_mode'] ?? 'ask_me'}';
    final source = '${t['source'] ?? 'system_default'}';
    final sensitive = t['sensitive_safeguard'] == true;
    final enabled = t['enabled'] != false;
    final saving = _pendingTools.contains(name);

    return Container(
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        border: Border(top: BorderSide(color: cs.outlineVariant.withValues(alpha: 0.45))),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Wrap(
            spacing: 6,
            runSpacing: 4,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
                decoration: BoxDecoration(
                  color: _tierColor(tier).withValues(alpha: 0.16),
                  borderRadius: BorderRadius.circular(999),
                ),
                child: Text(
                  'T$tier',
                  style: TextStyle(
                    fontSize: 10.5,
                    fontWeight: FontWeight.bold,
                    color: _tierColor(tier),
                  ),
                ),
              ),
              Text(
                name,
                style: const TextStyle(
                  fontFamily: 'monospace',
                  fontSize: 12.5,
                  fontWeight: FontWeight.bold,
                ),
              ),
              if (source == 'tool_override')
                Container(
                  padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 1),
                  decoration: BoxDecoration(
                    color: cs.primaryContainer,
                    borderRadius: BorderRadius.circular(999),
                  ),
                  child: Text('Custom', style: TextStyle(fontSize: 10, color: cs.primary)),
                ),
              if (sensitive)
                Container(
                  padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 1),
                  decoration: BoxDecoration(
                    color: Colors.amber.withValues(alpha: 0.18),
                    borderRadius: BorderRadius.circular(999),
                  ),
                  child: const Text(
                    'Safeguard',
                    style: TextStyle(fontSize: 10, color: Colors.amber),
                  ),
                ),
              if (!enabled)
                const Text('Disabled', style: TextStyle(fontSize: 10, color: Colors.redAccent)),
            ],
          ),
          const SizedBox(height: 4),
          Text(
            '${t['description'] ?? ''}',
            style: TextStyle(fontSize: 12, color: cs.onSurfaceVariant),
            maxLines: 2,
            overflow: TextOverflow.ellipsis,
          ),
          const SizedBox(height: 4),
          Text(
            'Server: ${t['server_name']} • Source: ${source.replaceAll('_', ' ')}'
            '${t['last_executed_at'] != null ? ' • Last run: ${'${t['last_executed_at']}'.substring(0, 16)}' : ''}',
            style: TextStyle(fontSize: 10.5, color: cs.onSurfaceVariant),
          ),
          const SizedBox(height: 8),
          Opacity(
            opacity: saving ? 0.6 : 1.0,
            child: SegmentedButton<String>(
              showSelectedIcon: false,
              segments: const [
                ButtonSegment(value: 'always_allow', label: Text('Allow')),
                ButtonSegment(value: 'ask_me', label: Text('Ask')),
                ButtonSegment(value: 'always_reject', label: Text('Reject')),
              ],
              selected: {mode},
              onSelectionChanged: saving
                  ? null
                  : (sel) {
                      if (sel.isNotEmpty) _setToolMode(t, sel.first);
                    },
            ),
          ),
        ],
      ),
    );
  }
}
