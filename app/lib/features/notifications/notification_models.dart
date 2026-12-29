// Typed models for persisted, per-user LiteAgent notifications.

class NotificationItem {
  final String id;
  final String userId;
  final String title;
  final String message;
  final String notificationType;
  final String category;
  final String? relatedChatId;
  final String? relatedTaskId;
  final String status;
  final bool isRead;
  final String createdAt;
  final String? readAt;
  final Map<String, dynamic> metadata;
  final List<String> actions;

  const NotificationItem({
    required this.id,
    this.userId = '',
    required this.title,
    this.message = '',
    this.notificationType = '',
    this.category = 'system',
    this.relatedChatId,
    this.relatedTaskId,
    this.status = 'delivered',
    this.isRead = false,
    this.createdAt = '',
    this.readAt,
    this.metadata = const {},
    this.actions = const [],
  });

  factory NotificationItem.fromJson(Map<String, dynamic> json) {
    final rawMeta = json['metadata'];
    final meta = rawMeta is Map
        ? rawMeta.map((k, v) => MapEntry('$k', v))
        : <String, dynamic>{};
    final rawActions = json['actions'] ?? meta['actions'];
    final actions = rawActions is List
        ? rawActions.map((e) => '$e').toList(growable: false)
        : const <String>[];
    return NotificationItem(
      id: '${json['id'] ?? ''}',
      userId: '${json['user_id'] ?? ''}',
      title: '${json['title'] ?? ''}',
      message: '${json['message'] ?? ''}',
      notificationType: '${json['notification_type'] ?? ''}',
      category: '${json['category'] ?? 'system'}',
      relatedChatId: json['related_chat_id']?.toString(),
      relatedTaskId: json['related_task_id']?.toString(),
      status: '${json['status'] ?? 'delivered'}',
      isRead: json['is_read'] == true,
      createdAt: '${json['created_at'] ?? ''}',
      readAt: json['read_at']?.toString(),
      metadata: meta,
      actions: actions,
    );
  }

  String? get approvalId {
    final v = metadata['approval_id']?.toString().trim();
    return (v == null || v.isEmpty) ? null : v;
  }

  bool get isPendingApproval {
    if (category != 'approval') return false;
    if (notificationType != 'approval_required' &&
        notificationType != 'approval_expiring') {
      return false;
    }
    if (approvalId == null) return false;
    final effectiveActions =
        actions.isNotEmpty ? actions : ((metadata['actions'] as List?) ?? const []).map((e) => '$e');
    if (!effectiveActions.contains('approve') && !effectiveActions.contains('reject')) {
      return false;
    }
    const resolved = {
      'approved',
      'rejected',
      'modified',
      'expired',
      'timeout',
      'resolved',
      'cancelled',
    };
    return !resolved.contains(status.toLowerCase());
  }

  NotificationItem copyWith({
    String? title,
    String? message,
    String? status,
    bool? isRead,
    String? readAt,
    Map<String, dynamic>? metadata,
    List<String>? actions,
  }) {
    return NotificationItem(
      id: id,
      userId: userId,
      title: title ?? this.title,
      message: message ?? this.message,
      notificationType: notificationType,
      category: category,
      relatedChatId: relatedChatId,
      relatedTaskId: relatedTaskId,
      status: status ?? this.status,
      isRead: isRead ?? this.isRead,
      createdAt: createdAt,
      readAt: readAt ?? this.readAt,
      metadata: metadata ?? this.metadata,
      actions: actions ?? this.actions,
    );
  }

  NotificationItem markRead(bool read, {String? at}) {
    return copyWith(
      isRead: read,
      readAt: read ? (at ?? DateTime.now().toUtc().toIso8601String()) : null,
    );
  }

  NotificationItem resolveApproval(String decision) {
    final nextMeta = <String, dynamic>{
      ...metadata,
      'actions': <String>[],
      'approval_resolved': decision,
    };
    return copyWith(
      status: decision == 'approve' ? 'approved' : 'rejected',
      isRead: true,
      readAt: DateTime.now().toUtc().toIso8601String(),
      metadata: nextMeta,
      actions: const [],
    );
  }
}

class NotificationPreferences {
  final bool chatCompletion;
  final bool taskApproval;
  final bool taskCompletion;
  final bool taskFailure;
  final bool browserPush;
  final bool desktopPush;
  final bool mobilePush;
  final bool soundEnabled;
  final String updatedAt;

  const NotificationPreferences({
    this.chatCompletion = true,
    this.taskApproval = true,
    this.taskCompletion = true,
    this.taskFailure = true,
    this.browserPush = true,
    this.desktopPush = true,
    this.mobilePush = true,
    this.soundEnabled = true,
    this.updatedAt = '',
  });

  factory NotificationPreferences.fromJson(Map<String, dynamic> json) {
    bool read(String key) => json[key] is bool ? json[key] as bool : true;
    return NotificationPreferences(
      chatCompletion: read('chat_completion'),
      taskApproval: read('task_approval'),
      taskCompletion: read('task_completion'),
      taskFailure: read('task_failure'),
      browserPush: read('browser_push'),
      desktopPush: read('desktop_push'),
      mobilePush: read('mobile_push'),
      soundEnabled: read('sound_enabled'),
      updatedAt: '${json['updated_at'] ?? ''}',
    );
  }

  Map<String, dynamic> toJson() => {
        'chat_completion': chatCompletion,
        'task_approval': taskApproval,
        'task_completion': taskCompletion,
        'task_failure': taskFailure,
        'browser_push': browserPush,
        'desktop_push': desktopPush,
        'mobile_push': mobilePush,
        'sound_enabled': soundEnabled,
      };

  bool valueOf(String key) {
    switch (key) {
      case 'chat_completion':
        return chatCompletion;
      case 'task_approval':
        return taskApproval;
      case 'task_completion':
        return taskCompletion;
      case 'task_failure':
        return taskFailure;
      case 'browser_push':
        return browserPush;
      case 'desktop_push':
        return desktopPush;
      case 'mobile_push':
        return mobilePush;
      case 'sound_enabled':
        return soundEnabled;
      default:
        return true;
    }
  }

  NotificationPreferences withValue(String key, bool value) {
    return NotificationPreferences(
      chatCompletion: key == 'chat_completion' ? value : chatCompletion,
      taskApproval: key == 'task_approval' ? value : taskApproval,
      taskCompletion: key == 'task_completion' ? value : taskCompletion,
      taskFailure: key == 'task_failure' ? value : taskFailure,
      browserPush: key == 'browser_push' ? value : browserPush,
      desktopPush: key == 'desktop_push' ? value : desktopPush,
      mobilePush: key == 'mobile_push' ? value : mobilePush,
      soundEnabled: key == 'sound_enabled' ? value : soundEnabled,
      updatedAt: updatedAt,
    );
  }

  static const List<(String, String, String)> toggles = [
    ('chat_completion', 'Chat completed', 'When an AI response finishes'),
    ('task_approval', 'Task approvals', 'Approval requests, expiry, and results'),
    ('task_completion', 'Task completed', 'Background jobs, workflows, and ready outputs'),
    ('task_failure', 'Task failed / cancelled', 'Errors, timeouts, and cancellations'),
    ('browser_push', 'Browser push', 'Browser notifications on paired web clients'),
    ('desktop_push', 'Desktop notifications', 'Native system notifications on desktop'),
    ('mobile_push', 'Mobile push', 'Push notifications on Android / iOS (FCM)'),
    ('sound_enabled', 'Notification sound', 'Play a chime for new notifications'),
  ];
}
