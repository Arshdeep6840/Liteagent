import 'dart:async';

import 'package:flutter/material.dart';

import '../../core/theme.dart';
import '../common/ui_components.dart';
import 'notification_controller.dart';
import 'notification_models.dart';

/// Opens the cross-platform Notification Center panel for the current user.
Future<void> showNotificationCenter({
  required BuildContext context,
  required NotificationController controller,
  required Future<void> Function(NotificationItem item) onNavigate,
}) async {
  await showModalBottomSheet<void>(
    context: context,
    isScrollControlled: true,
    useSafeArea: true,
    backgroundColor: Colors.transparent,
    builder: (sheetContext) => SizedBox(
      height: MediaQuery.of(sheetContext).size.height * 0.84,
      child: NotificationCenterSheet(
        controller: controller,
        onNavigate: onNavigate,
      ),
    ),
  );
}

String _formatNotificationTime(String iso) {
  final parsed = DateTime.tryParse(iso);
  if (parsed == null) return '';
  final local = parsed.toLocal();
  final now = DateTime.now();
  final hh = local.hour.toString().padLeft(2, '0');
  final mm = local.minute.toString().padLeft(2, '0');
  if (local.year == now.year && local.month == now.month && local.day == now.day) {
    return '$hh:$mm';
  }
  const months = [
    'Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun',
    'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec',
  ];
  return '${months[local.month - 1]} ${local.day} $hh:$mm';
}

String _categoryLabel(String category) {
  switch (category) {
    case 'chat':
      return 'Chat';
    case 'approval':
      return 'Approval';
    case 'task':
      return 'Task';
    default:
      return 'System';
  }
}

IconData _iconFor(NotificationItem item) {
  final type = item.notificationType;
  if (item.category == 'approval' || type.startsWith('approval_')) {
    return Icons.shield_outlined;
  }
  if (type == 'task_failed' || type == 'task_cancelled') {
    return Icons.error_outline;
  }
  if (item.category == 'task' || type.startsWith('task_')) {
    return Icons.task_alt_outlined;
  }
  if (item.category == 'chat' || type.startsWith('chat_')) {
    return Icons.chat_bubble_outline;
  }
  return Icons.notifications_none_rounded;
}

Color _tintFor(BuildContext context, NotificationItem item) {
  final scheme = Theme.of(context).colorScheme;
  if (item.category == 'approval' || item.notificationType.startsWith('approval_')) {
    return LiteAgentTokens.warning;
  }
  if (item.notificationType == 'task_failed' || item.notificationType == 'task_cancelled') {
    return LiteAgentTokens.danger;
  }
  if (item.category == 'task' || item.notificationType.startsWith('task_')) {
    return LiteAgentTokens.success;
  }
  return scheme.primary;
}

class NotificationCenterSheet extends StatefulWidget {
  final NotificationController controller;
  final Future<void> Function(NotificationItem item) onNavigate;

  const NotificationCenterSheet({
    super.key,
    required this.controller,
    required this.onNavigate,
  });

  @override
  State<NotificationCenterSheet> createState() => _NotificationCenterSheetState();
}

class _NotificationCenterSheetState extends State<NotificationCenterSheet> {
  @override
  void initState() {
    super.initState();
    unawaited(widget.controller.refresh());
  }

  void _snack(String message) {
    if (!mounted || message.isEmpty) return;
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(content: Text(message), duration: const Duration(seconds: 2)),
    );
  }

  Future<void> _openItem(NotificationItem item) async {
    if (!item.isRead) {
      unawaited(widget.controller.markRead(item));
    }
    if (mounted) Navigator.of(context).pop();
    await widget.onNavigate(item);
  }

  Future<void> _decide(NotificationItem item, String decision) async {
    final error = await widget.controller.decideApproval(item, decision);
    if (error != null) _snack(error);
  }

  Future<void> _markAllRead() async {
    final error = await widget.controller.markAllRead();
    if (error != null) _snack(error);
  }

  Future<void> _clearAll() async {
    final error = await widget.controller.clearAll();
    if (error != null) _snack(error);
  }

  Future<void> _retryDeliveries() async {
    final res = await widget.controller.retryDeliveries();
    if (res != null) _snack(res);
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Material(
      color: theme.colorScheme.surface,
      borderRadius: const BorderRadius.vertical(top: Radius.circular(20)),
      clipBehavior: Clip.antiAlias,
      child: ListenableBuilder(
        listenable: widget.controller,
        builder: (context, _) {
          final controller = widget.controller;
          final items = controller.items;
          return Column(
            children: [
              Padding(
                padding: const EdgeInsets.fromLTRB(16, 10, 8, 6),
                child: Row(
                  children: [
                    Icon(Icons.notifications_active_outlined, size: 20,
                        color: theme.colorScheme.primary),
                    const SizedBox(width: 8),
                    Text(
                      'Notifications',
                      style: theme.textTheme.titleMedium?.copyWith(
                        fontWeight: FontWeight.w700,
                      ),
                    ),
                    if (controller.unreadCount > 0) ...[
                      const SizedBox(width: 8),
                      Container(
                        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 2),
                        decoration: BoxDecoration(
                          color: theme.colorScheme.primary.withValues(alpha: 0.14),
                          borderRadius: BorderRadius.circular(999),
                        ),
                        child: Text(
                          '${controller.unreadCount} unread',
                          style: TextStyle(
                            fontSize: 11,
                            fontWeight: FontWeight.w600,
                            color: theme.colorScheme.primary,
                          ),
                        ),
                      ),
                    ],
                    const Spacer(),
                    IconButton(
                      tooltip: 'Retry failed deliveries',
                      visualDensity: VisualDensity.compact,
                      icon: const Icon(Icons.refresh_rounded, size: 20),
                      onPressed: controller.hasToken ? _retryDeliveries : null,
                    ),
                    IconButton(
                      tooltip: 'Mark all read',
                      visualDensity: VisualDensity.compact,
                      icon: const Icon(Icons.done_all_rounded, size: 20),
                      onPressed: controller.hasToken && controller.unreadCount > 0
                          ? _markAllRead
                          : null,
                    ),
                    IconButton(
                      tooltip: 'Clear all',
                      visualDensity: VisualDensity.compact,
                      icon: const Icon(Icons.delete_sweep_outlined, size: 20),
                      onPressed: controller.hasToken ? _clearAll : null,
                    ),
                    IconButton(
                      tooltip: 'Close',
                      visualDensity: VisualDensity.compact,
                      icon: const Icon(Icons.close_rounded, size: 20),
                      onPressed: () => Navigator.of(context).maybePop(),
                    ),
                  ],
                ),
              ),
              SingleChildScrollView(
                scrollDirection: Axis.horizontal,
                padding: const EdgeInsets.fromLTRB(12, 0, 12, 8),
                child: Row(
                  children: [
                    for (final f in NotificationController.filters)
                      Padding(
                        padding: const EdgeInsets.only(right: 6),
                        child: ChoiceChip(
                          label: Text(switch (f) {
                            'unread' => 'Unread',
                            'chat' => 'Chat',
                            'approvals' => 'Approvals',
                            _ => 'All',
                          }),
                          selected: controller.filter == f,
                          onSelected: (_) {
                            unawaited(controller.setFilter(f));
                          },
                        ),
                      ),
                  ],
                ),
              ),
              if (controller.loading) const LinearProgressIndicator(minHeight: 2),
              if (controller.error != null)
                Padding(
                  padding: const EdgeInsets.fromLTRB(12, 4, 12, 6),
                  child: ErrorBannerView(
                    message: controller.error!,
                    onRetry: () => unawaited(controller.refresh()),
                  ),
                ),
              Expanded(
                child: !controller.hasToken
                    ? const EmptyStateView(
                        icon: Icons.key_outlined,
                        title: 'Sign in to sync notifications',
                        subtitle:
                            'Connect your personal token in Settings to receive '
                            'chat, task, and approval notifications across devices.',
                      )
                    : items.isEmpty
                        ? EmptyStateView(
                            icon: Icons.notifications_none_rounded,
                            title: 'No notifications',
                            subtitle: switch (controller.filter) {
                              'unread' => "You're all caught up.",
                              'chat' => 'No chat completion notifications yet.',
                              'approvals' => 'No approval notifications yet.',
                              _ => 'Chat completions, tasks, and approvals will appear here.',
                            },
                          )
                        : RefreshIndicator(
                            onRefresh: controller.refresh,
                            child: ListView.separated(
                              padding: const EdgeInsets.fromLTRB(10, 4, 10, 16),
                              itemCount: items.length,
                              separatorBuilder: (_, __) => const SizedBox(height: 6),
                              itemBuilder: (context, idx) => _NotificationTile(
                                item: items[idx],
                                resolving: controller.isResolvingApproval(
                                  items[idx].approvalId,
                                ),
                                onTap: () => _openItem(items[idx]),
                                onMarkRead: () => unawaited(
                                  controller.markRead(items[idx]),
                                ),
                                onDelete: () async {
                                  final err =
                                      await controller.deleteNotification(items[idx]);
                                  if (err != null) _snack(err);
                                },
                                onApprove: () => _decide(items[idx], 'approve'),
                                onReject: () => _decide(items[idx], 'reject'),
                              ),
                            ),
                          ),
              ),
              Container(
                width: double.infinity,
                padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
                decoration: BoxDecoration(
                  border: Border(
                    top: BorderSide(color: theme.dividerColor.withValues(alpha: 0.5)),
                  ),
                ),
                child: Row(
                  children: [
                    Icon(
                      controller.connected ? Icons.sensors : Icons.sensors_off,
                      size: 14,
                      color: controller.connected
                          ? LiteAgentTokens.success
                          : theme.colorScheme.onSurfaceVariant,
                    ),
                    const SizedBox(width: 6),
                    Expanded(
                      child: Text(
                        controller.connected
                            ? 'Live sync active'
                            : (controller.hasToken
                                ? 'Connecting to live sync...'
                                : 'No token'),
                        style: TextStyle(
                          fontSize: 11.5,
                          color: theme.colorScheme.onSurfaceVariant,
                        ),
                      ),
                    ),
                    Text(
                      '${items.length} shown',
                      style: TextStyle(
                        fontSize: 11.5,
                        color: theme.colorScheme.onSurfaceVariant,
                      ),
                    ),
                  ],
                ),
              ),
            ],
          );
        },
      ),
    );
  }
}

class _NotificationTile extends StatelessWidget {
  final NotificationItem item;
  final bool resolving;
  final VoidCallback onTap;
  final VoidCallback onMarkRead;
  final VoidCallback onDelete;
  final VoidCallback onApprove;
  final VoidCallback onReject;

  const _NotificationTile({
    required this.item,
    required this.resolving,
    required this.onTap,
    required this.onMarkRead,
    required this.onDelete,
    required this.onApprove,
    required this.onReject,
  });

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final tint = _tintFor(context, item);
    final pending = item.isPendingApproval && !resolving;
    return Material(
      color: item.isRead
          ? theme.colorScheme.surfaceContainerHighest.withValues(alpha: 0.28)
          : theme.colorScheme.primary.withValues(alpha: 0.08),
      borderRadius: BorderRadius.circular(12),
      child: InkWell(
        borderRadius: BorderRadius.circular(12),
        onTap: onTap,
        child: Padding(
          padding: const EdgeInsets.fromLTRB(10, 9, 6, 9),
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Container(
                width: 30,
                height: 30,
                decoration: BoxDecoration(
                  color: tint.withValues(alpha: 0.12),
                  borderRadius: BorderRadius.circular(9),
                  border: Border.all(color: tint.withValues(alpha: 0.32)),
                ),
                child: Icon(_iconFor(item), size: 16, color: tint),
              ),
              const SizedBox(width: 9),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Row(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Expanded(
                          child: Text(
                            item.title.isEmpty ? 'Notification' : item.title,
                            maxLines: 2,
                            overflow: TextOverflow.ellipsis,
                            style: theme.textTheme.bodyMedium?.copyWith(
                              fontWeight:
                                  item.isRead ? FontWeight.w500 : FontWeight.w700,
                            ),
                          ),
                        ),
                        const SizedBox(width: 6),
                        Text(
                          _formatNotificationTime(item.createdAt),
                          style: theme.textTheme.labelSmall?.copyWith(
                            color: theme.colorScheme.onSurfaceVariant,
                          ),
                        ),
                      ],
                    ),
                    if (item.message.isNotEmpty) ...[
                      const SizedBox(height: 3),
                      Text(
                        item.message,
                        maxLines: 3,
                        overflow: TextOverflow.ellipsis,
                        style: theme.textTheme.bodySmall?.copyWith(
                          color: theme.colorScheme.onSurfaceVariant,
                          height: 1.35,
                        ),
                      ),
                    ],
                    const SizedBox(height: 6),
                    Wrap(
                      spacing: 6,
                      runSpacing: 4,
                      crossAxisAlignment: WrapCrossAlignment.center,
                      children: [
                        Container(
                          padding: const EdgeInsets.symmetric(
                            horizontal: 7,
                            vertical: 2,
                          ),
                          decoration: BoxDecoration(
                            borderRadius: BorderRadius.circular(999),
                            border: Border.all(
                              color: theme.dividerColor.withValues(alpha: 0.7),
                            ),
                          ),
                          child: Text(
                            _categoryLabel(item.category),
                            style: theme.textTheme.labelSmall?.copyWith(
                              fontSize: 10,
                              color: theme.colorScheme.onSurfaceVariant,
                              letterSpacing: 0.4,
                            ),
                          ),
                        ),
                        if (pending) ...[
                          OutlinedButton(
                            onPressed: onReject,
                            style: OutlinedButton.styleFrom(
                              minimumSize: const Size(0, 30),
                              padding: const EdgeInsets.symmetric(horizontal: 10),
                              foregroundColor: LiteAgentTokens.danger,
                              visualDensity: VisualDensity.compact,
                            ),
                            child: const Text('Reject'),
                          ),
                          FilledButton(
                            onPressed: onApprove,
                            style: FilledButton.styleFrom(
                              minimumSize: const Size(0, 30),
                              padding: const EdgeInsets.symmetric(horizontal: 12),
                              visualDensity: VisualDensity.compact,
                            ),
                            child: const Text('Approve'),
                          ),
                        ] else if (resolving)
                          const SizedBox(
                            width: 16,
                            height: 16,
                            child: CircularProgressIndicator(strokeWidth: 2),
                          ),
                      ],
                    ),
                  ],
                ),
              ),
              Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  if (!item.isRead)
                    IconButton(
                      tooltip: 'Mark read',
                      visualDensity: VisualDensity.compact,
                      padding: EdgeInsets.zero,
                      constraints: const BoxConstraints(minWidth: 32, minHeight: 32),
                      icon: const Icon(Icons.check_rounded, size: 17),
                      onPressed: onMarkRead,
                    ),
                  IconButton(
                    tooltip: 'Delete notification',
                    visualDensity: VisualDensity.compact,
                    padding: EdgeInsets.zero,
                    constraints: const BoxConstraints(minWidth: 32, minHeight: 32),
                    icon: const Icon(Icons.close_rounded, size: 17),
                    onPressed: onDelete,
                  ),
                ],
              ),
            ],
          ),
        ),
      ),
    );
  }
}

/// Toggle grid for synced per-user notification preferences in Settings.
class NotificationPreferencesCard extends StatelessWidget {
  final NotificationController controller;

  const NotificationPreferencesCard({super.key, required this.controller});

  Future<void> _toggle(BuildContext context, String key, bool value) async {
    final error = await controller.togglePreference(key, value);
    if (error != null && context.mounted) {
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text('Preference update failed: $error')),
      );
    }
  }

  Future<void> _retry(BuildContext context) async {
    final res = await controller.retryDeliveries();
    if (res != null && context.mounted) {
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(res)));
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return ListenableBuilder(
      listenable: controller,
      builder: (context, _) {
        final prefs = controller.prefs;
        return Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                Icon(Icons.notifications_outlined,
                    size: 19, color: theme.colorScheme.primary),
                const SizedBox(width: 7),
                const Text(
                  'Notifications',
                  style: TextStyle(fontWeight: FontWeight.bold),
                ),
              ],
            ),
            const SizedBox(height: 4),
            Text(
              'Synced across your paired Web, Desktop, and Mobile devices.',
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
              ),
            ),
            const SizedBox(height: 8),
            if (!controller.hasToken)
              Text(
                'Connect a personal token above to sync notification preferences.',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              )
            else ...[
              const Text(
                'Events',
                style: TextStyle(
                  fontSize: 11,
                  fontWeight: FontWeight.w700,
                  letterSpacing: 0.5,
                ),
              ),
              for (final t in NotificationPreferences.toggles.take(4))
                SwitchListTile(
                  dense: true,
                  contentPadding: EdgeInsets.zero,
                  title: Text(t.$2, style: const TextStyle(fontSize: 13.5)),
                  subtitle: Text(t.$3, style: const TextStyle(fontSize: 11.5)),
                  value: prefs.valueOf(t.$1),
                  onChanged: (v) => _toggle(context, t.$1, v),
                ),
              const SizedBox(height: 4),
              const Text(
                'Delivery channels',
                style: TextStyle(
                  fontSize: 11,
                  fontWeight: FontWeight.w700,
                  letterSpacing: 0.5,
                ),
              ),
              for (final t in NotificationPreferences.toggles.skip(4))
                SwitchListTile(
                  dense: true,
                  contentPadding: EdgeInsets.zero,
                  title: Text(t.$2, style: const TextStyle(fontSize: 13.5)),
                  subtitle: Text(t.$3, style: const TextStyle(fontSize: 11.5)),
                  value: prefs.valueOf(t.$1),
                  onChanged: (v) => _toggle(context, t.$1, v),
                ),
              const SizedBox(height: 4),
              TextButton.icon(
                onPressed: () => _retry(context),
                icon: const Icon(Icons.refresh_rounded, size: 16),
                label: const Text('Retry failed deliveries'),
              ),
            ],
          ],
        );
      },
    );
  }
}
