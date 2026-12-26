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
      appBar: AppBar(
        title: const Text('Agents & Tools'),
        actions: [
          IconButton(
            tooltip: 'Permissions & Approvals',
            icon: const Icon(Icons.shield_outlined),
            onPressed: () => Navigator.of(context).push(
              MaterialPageRoute(
                builder: (_) => PermissionsScreen(apiClient: widget.apiClient),
              ),
            ),
          ),
          IconButton(
            tooltip: 'Refresh tools',
            icon: const Icon(Icons.refresh),
            onPressed: _loadTools,
          ),
        ],
      ),
      body: RefreshIndicator(
        onRefresh: _loadTools,
        child: ListView(
          padding: const EdgeInsets.all(LiteAgentTokens.lg),
          children: [
            GridView.count(
              crossAxisCount: 2,
              crossAxisSpacing: LiteAgentTokens.md,
              mainAxisSpacing: LiteAgentTokens.md,
              shrinkWrap: true,
              physics: const NeverScrollableScrollPhysics(),
              childAspectRatio: 1.55,
              children: [
                _QuickModuleCard(
                  icon: Icons.phonelink_setup_outlined,
                  title: 'Device Control',
                  subtitle: 'PC, mobile & kill-switch',
                  onTap: () => Navigator.of(context).push(
                    MaterialPageRoute(
                      builder: (_) => DeviceControlScreen(apiClient: widget.apiClient),
                    ),
                  ),
                ),
                _QuickModuleCard(
                  icon: Icons.folder_outlined,
                  title: 'Knowledge',
                  subtitle: 'RAG documents',
                  onTap: () => Navigator.of(context).push(
                    MaterialPageRoute(
                      builder: (_) => KnowledgeDrawer(apiClient: widget.apiClient),
                    ),
                  ),
                ),
                _QuickModuleCard(
                  icon: Icons.psychology_outlined,
                  title: 'Memory',
                  subtitle: 'Saved preferences',
                  onTap: () => Navigator.of(context).push(
                    MaterialPageRoute(
                      builder: (_) => MemoryScreen(apiClient: widget.apiClient),
                    ),
                  ),
                ),
                _QuickModuleCard(
                  icon: Icons.schedule_outlined,
                  title: 'Scheduled Jobs',
                  subtitle: 'Automated prompts',
                  onTap: () => Navigator.of(context).push(
                    MaterialPageRoute(
                      builder: (_) => JobsScreen(apiClient: widget.apiClient),
                    ),
                  ),
                ),
              ],
            ),
            const SizedBox(height: LiteAgentTokens.xl),
            Row(
              children: [
                Text(
                  'Connected MCP Tools',
                  style: Theme.of(context).textTheme.titleMedium?.copyWith(
                        fontWeight: FontWeight.w600,
                      ),
                ),
                const Spacer(),
                if (_tools.isNotEmpty)
                  Text(
                    '${_tools.length} tools',
                    style: Theme.of(context).textTheme.bodySmall,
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
                  child: Card(
                    child: ExpansionTile(
                      shape: const Border(),
                      collapsedShape: const Border(),
                      leading: const Icon(Icons.dns_outlined, size: 20),
                      title: Text(
                        entry.key,
                        style: const TextStyle(fontWeight: FontWeight.w600),
                      ),
                      subtitle: Text(
                        '${entry.value.where((t) => t['enabled'] == true).length}/${entry.value.length} enabled',
                        style: const TextStyle(fontSize: 12),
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
                              style: const TextStyle(fontSize: 12),
                            ),
                          ),
                      ],
                    ),
                  ),
                ),
          ],
        ),
      ),
    );
  }
}

class _QuickModuleCard extends StatelessWidget {
  final IconData icon;
  final String title;
  final String subtitle;
  final VoidCallback onTap;

  const _QuickModuleCard({
    required this.icon,
    required this.title,
    required this.subtitle,
    required this.onTap,
  });

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Card(
      child: InkWell(
        borderRadius: BorderRadius.circular(LiteAgentTokens.radiusLg),
        onTap: onTap,
        child: Padding(
          padding: const EdgeInsets.all(LiteAgentTokens.md),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            mainAxisAlignment: MainAxisAlignment.center,
            children: [
              Icon(icon, size: 22, color: theme.colorScheme.primary),
              const SizedBox(height: 8),
              Text(
                title,
                style: const TextStyle(fontWeight: FontWeight.w600, fontSize: 14),
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
              ),
              Text(
                subtitle,
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
              ),
            ],
          ),
        ),
      ),
    );
  }
}
