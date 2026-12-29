import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../../core/api_client.dart';
import '../../core/theme.dart';
import '../automation/jobs_screen.dart';
import '../common/ui_components.dart';
import '../device_control/device_control_screen.dart';
import '../knowledge/knowledge_drawer.dart';
import '../memory/memory_screen.dart';
import '../permissions/permissions_screen.dart';

/// Unified Agents, MCP Tools, Device Control, Knowledge, Memory & Jobs hub.
class ToolsHubScreen extends StatefulWidget {
  final LiteAgentApiClient apiClient;

  const ToolsHubScreen({super.key, required this.apiClient});

  @override
  State<ToolsHubScreen> createState() => _ToolsHubScreenState();
}

class _ToolsHubScreenState extends State<ToolsHubScreen> {
  List<Map<String, dynamic>> _tools = [];
  bool _loading = true;
  String? _error;

  @override
  void initState() {
    super.initState();
    _loadTools();
  }

  Future<void> _loadTools() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final list = await widget.apiClient.listTools();
      if (mounted) setState(() => _tools = list);
    } catch (e) {
      if (mounted) setState(() => _error = 'Cannot reach Hub tools: $e');
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  Future<void> _toggle(Map<String, dynamic> tool, bool val) async {
    final name = '${tool['name']}';
    setState(() => tool['enabled'] = val);
    HapticFeedback.selectionClick();
    try {
      await widget.apiClient.toggleTool(name: name, enabled: val);
    } catch (e) {
      if (mounted) {
        setState(() {
          tool['enabled'] = !val;
          _error = 'Failed to toggle $name: $e';
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final grouped = <String, List<Map<String, dynamic>>>{};
    for (final t in _tools) {
      final srv = '${t['server_name'] ?? 'other'}';
      grouped.putIfAbsent(srv, () => []).add(t);
    }

    return Scaffold(
      backgroundColor: const Color(0xFF0C102E),
      appBar: AppBar(
        backgroundColor: Colors.transparent,
        title: const Text('Tools & Shortcuts', style: TextStyle(fontWeight: FontWeight.w700, color: Colors.white)),
        actions: [
          IconButton(
            tooltip: 'Permissions & Approvals',
            icon: const Icon(Icons.shield_outlined, color: Colors.white),
            onPressed: () => Navigator.of(context).push(
              MaterialPageRoute(
                builder: (_) => PermissionsScreen(apiClient: widget.apiClient),
              ),
            ),
          ),
          IconButton(
            tooltip: 'Refresh tools',
            icon: const Icon(Icons.refresh, color: Colors.white),
            onPressed: _loadTools,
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
          onRefresh: _loadTools,
          child: ListView(
            padding: const EdgeInsets.all(LiteAgentTokens.lg),
            children: [
              const Padding(
                padding: EdgeInsets.only(bottom: 10, left: 2),
                child: Text(
                  'Productivity & Control',
                  style: TextStyle(color: Colors.white, fontWeight: FontWeight.w700, fontSize: 14),
                ),
              ),
              for (final mod in [
                (Icons.phonelink_setup_outlined, 'Device Control', 'PC, mobile & emergency stop', const Color(0xFF3B82F6), () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => DeviceControlScreen(apiClient: widget.apiClient)))),
                (Icons.folder_outlined, 'Knowledge Base', 'Uploaded RAG documents', const Color(0xFF8B5CF6), () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => KnowledgeDrawer(apiClient: widget.apiClient)))),
                (Icons.psychology_outlined, 'Long-Term Memory', 'Saved user preferences & facts', const Color(0xFF06B6D4), () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => MemoryScreen(apiClient: widget.apiClient)))),
                (Icons.schedule_outlined, 'Scheduled Jobs', 'Automated recurring tasks', const Color(0xFFF59E0B), () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => JobsScreen(apiClient: widget.apiClient)))),
              ])
                Padding(
                  padding: const EdgeInsets.only(bottom: 10),
                  child: Container(
                    decoration: BoxDecoration(
                      gradient: LiteAgentTokens.lavenderCardGradient,
                      borderRadius: BorderRadius.circular(18),
                      boxShadow: const [BoxShadow(color: Color(0x28000000), blurRadius: 12, offset: Offset(0, 4))],
                    ),
                    child: ListTile(
                      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(18)),
                      leading: Container(
                        width: 42,
                        height: 42,
                        decoration: BoxDecoration(
                          borderRadius: BorderRadius.circular(12),
                          color: mod.$4.withValues(alpha: 0.16),
                        ),
                        child: Icon(mod.$1, color: mod.$4),
                      ),
                      title: Text(
                        mod.$2,
                        style: const TextStyle(fontWeight: FontWeight.w700, color: Color(0xFF0F172A)),
                      ),
                      subtitle: Text(
                        mod.$3,
                        style: const TextStyle(fontSize: 12.5, color: Color(0xFF475569)),
                      ),
                      trailing: const Icon(Icons.chevron_right_rounded, color: Color(0xFF334155)),
                      onTap: mod.$5,
                    ),
                  ),
                ),
              const SizedBox(height: LiteAgentTokens.lg),
              Row(
                children: [
                  const Text(
                    'Connected MCP Tools',
                    style: TextStyle(color: Colors.white, fontWeight: FontWeight.w700, fontSize: 14.5),
                  ),
                  const Spacer(),
                  if (_tools.isNotEmpty)
                    Text(
                      '${_tools.length} tools',
                      style: const TextStyle(color: Colors.white60, fontSize: 12),
                    ),
                ],
              ),
              const SizedBox(height: LiteAgentTokens.sm),
              if (_error != null) ...[
                ErrorBannerView(message: _error!, onRetry: _loadTools),
                const SizedBox(height: LiteAgentTokens.md),
              ],
              if (_loading)
                const Padding(
                  padding: EdgeInsets.all(LiteAgentTokens.xl),
                  child: Center(child: CircularProgressIndicator()),
                )
              else if (grouped.isEmpty)
                EmptyStateView(
                  icon: Icons.extension_off_outlined,
                  title: 'No tools loaded',
                  subtitle: 'Connect to your Hub in Settings to manage MCP tools.',
                  action: OutlinedButton(onPressed: _loadTools, child: const Text('Retry')),
                )
              else
                for (final entry in grouped.entries)
                  Padding(
                    padding: const EdgeInsets.only(bottom: LiteAgentTokens.md),
                    child: Container(
                      decoration: BoxDecoration(
                        color: const Color(0xFF192052).withValues(alpha: 0.85),
                        borderRadius: BorderRadius.circular(18),
                        border: Border.all(color: Colors.white.withValues(alpha: 0.12)),
                      ),
                      child: ExpansionTile(
                        shape: const Border(),
                        collapsedShape: const Border(),
                        iconColor: Colors.white,
                        collapsedIconColor: Colors.white70,
                        leading: const Icon(Icons.dns_outlined, size: 20, color: Color(0xFF60A5FA)),
                        title: Text(
                          entry.key,
                          style: const TextStyle(fontWeight: FontWeight.w600, color: Colors.white),
                        ),
                        subtitle: Text(
                          '${entry.value.where((t) => t['enabled'] == true).length}/${entry.value.length} enabled',
                          style: const TextStyle(fontSize: 12, color: Colors.white60),
                        ),
                        children: [
                          for (final t in entry.value)
                            SwitchListTile(
                              dense: true,
                              value: t['enabled'] == true,
                              onChanged: (v) => _toggle(t, v),
                              title: Row(
                                children: [
                                  Expanded(
                                    child: Text(
                                      '${t['name']}',
                                      style: const TextStyle(
                                        fontFamily: 'monospace',
                                        fontSize: 13,
                                        color: Colors.white,
                                      ),
                                    ),
                                  ),
                                  const SizedBox(width: 6),
                                  RiskTierBadge(tier: (t['risk_tier'] as num?)?.toInt() ?? 1),
                                ],
                              ),
                              subtitle: Text(
                                '${t['description'] ?? ''}',
                                maxLines: 2,
                                overflow: TextOverflow.ellipsis,
                                style: const TextStyle(fontSize: 12, color: Colors.white60),
                              ),
                            ),
                        ],
                      ),
                    ),
                  ),
            ],
          ),
        ),
      ),
    );
  }
}
