import 'dart:async';
import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../../core/api_client.dart';
import '../../core/theme.dart';
import '../device_control/mobile_bridge.dart';

/// Single configured social link entry returned by the Hub backend.
class DeveloperSocialLink {
  final String platform;
  final String label;
  final String url;

  const DeveloperSocialLink({
    required this.platform,
    required this.label,
    required this.url,
  });

  factory DeveloperSocialLink.fromJson(Map<String, dynamic> json) {
    return DeveloperSocialLink(
      platform: '${json['platform'] ?? 'other'}'.toLowerCase(),
      label: '${json['label'] ?? ''}'.trim(),
      url: '${json['url'] ?? ''}'.trim(),
    );
  }
}

/// Public Developer Profile / My Identity model (unset fields stay empty).
class DeveloperProfile {
  final bool isVisible;
  final bool hasProfile;
  final String displayName;
  final String avatarUrl;
  final String professionalTitle;
  final String bio;
  final String email;
  final String phone;
  final String phoneHref;
  final String location;
  final List<DeveloperSocialLink> socialLinks;
  final String etag;
  final String updatedAt;

  const DeveloperProfile({
    this.isVisible = false,
    this.hasProfile = false,
    this.displayName = '',
    this.avatarUrl = '',
    this.professionalTitle = '',
    this.bio = '',
    this.email = '',
    this.phone = '',
    this.phoneHref = '',
    this.location = '',
    this.socialLinks = const [],
    this.etag = '',
    this.updatedAt = '',
  });

  bool get shouldDisplay => isVisible && hasProfile;

  String get initials {
    final trimmed = displayName.trim();
    if (trimmed.isEmpty) return 'LA';
    return trimmed
        .split(RegExp(r'\s+'))
        .where((w) => w.isNotEmpty)
        .take(2)
        .map((w) => w[0])
        .join()
        .toUpperCase();
  }

  factory DeveloperProfile.fromJson(Map<String, dynamic> json) {
    final rawLinks = json['social_links'];
    final links = <DeveloperSocialLink>[];
    if (rawLinks is List) {
      for (final item in rawLinks) {
        if (item is Map<String, dynamic>) {
          final parsed = DeveloperSocialLink.fromJson(item);
          if (MobileDeviceBridge.sanitizeSafeUrl(parsed.url) != null) {
            links.add(parsed);
          }
        }
      }
    }
    return DeveloperProfile(
      isVisible: json['is_visible'] == true,
      hasProfile: json['has_profile'] == true,
      displayName: '${json['display_name'] ?? ''}'.trim(),
      avatarUrl: '${json['avatar_url'] ?? ''}'.trim(),
      professionalTitle: '${json['professional_title'] ?? ''}'.trim(),
      bio: '${json['bio'] ?? ''}'.trim(),
      email: '${json['email'] ?? ''}'.trim(),
      phone: '${json['phone'] ?? ''}'.trim(),
      phoneHref: '${json['phone_href'] ?? ''}'.trim(),
      location: '${json['location'] ?? ''}'.trim(),
      socialLinks: links,
      etag: '${json['etag'] ?? ''}'.trim(),
      updatedAt: '${json['updated_at'] ?? ''}'.trim(),
    );
  }
}

/// Live-updating controller fetching the profile and subscribing to `/api/v1/profile/events`.
class DeveloperProfileController extends ChangeNotifier {
  final LiteAgentApiClient apiClient;
  DeveloperProfile _profile = const DeveloperProfile();
  StreamSubscription<SseEvent>? _sseSub;
  Timer? _reconnectTimer;
  int _attempt = 0;
  bool _disposed = false;
  bool _started = false;

  DeveloperProfileController({required this.apiClient});

  DeveloperProfile get profile => _profile;

  void start() {
    if (_disposed || _started) return;
    _started = true;
    unawaited(refresh());
    _connectStream();
  }

  Future<void> refresh() async {
    if (_disposed) return;
    try {
      final raw = await apiClient.fetchDeveloperProfile(etag: _profile.etag).timeout(
            const Duration(seconds: 4),
          );
      if (_disposed || raw['_not_modified'] == true) return;
      _profile = DeveloperProfile.fromJson(raw);
      notifyListeners();
    } catch (_) {
      // Retain last cached profile when Hub is temporarily offline.
    }
  }

  void _connectStream() {
    if (_disposed) return;
    _sseSub?.cancel();
    _reconnectTimer?.cancel();
    try {
      _sseSub = apiClient.streamProfileEvents().listen(
        (ev) {
          _attempt = 0;
          if (ev.event == 'profile_changed') {
            _profile = DeveloperProfile.fromJson(ev.data);
            if (!_disposed) notifyListeners();
          }
        },
        onError: (_) => _scheduleReconnect(),
        onDone: _scheduleReconnect,
        cancelOnError: true,
      );
    } catch (_) {
      _scheduleReconnect();
    }
  }

  void _scheduleReconnect() {
    if (_disposed || !_started) return;
    _attempt++;
    final seconds = (1 << (_attempt.clamp(1, 5))).clamp(2, 30);
    _reconnectTimer?.cancel();
    _reconnectTimer = Timer(Duration(seconds: seconds), () {
      if (!_disposed) {
        unawaited(refresh());
        _connectStream();
      }
    });
  }

  @override
  void dispose() {
    _disposed = true;
    _started = false;
    _reconnectTimer?.cancel();
    _sseSub?.cancel();
    super.dispose();
  }
}

IconData _iconForPlatform(String platform) {
  switch (platform.toLowerCase()) {
    case 'linkedin':
      return Icons.work_outline_rounded;
    case 'github':
      return Icons.code_rounded;
    case 'instagram':
      return Icons.photo_camera_outlined;
    case 'twitter':
    case 'x':
      return Icons.alternate_email_rounded;
    case 'youtube':
      return Icons.play_circle_outline_rounded;
    case 'medium':
      return Icons.article_outlined;
    case 'huggingface':
      return Icons.smart_toy_outlined;
    case 'portfolio':
    case 'website':
      return Icons.language_rounded;
    default:
      return Icons.link_rounded;
  }
}

/// Reusable circular avatar with network image + graceful initials fallback.
class DeveloperProfileAvatar extends StatelessWidget {
  final DeveloperProfile profile;
  final LiteAgentApiClient apiClient;
  final double size;

  const DeveloperProfileAvatar({
    super.key,
    required this.profile,
    required this.apiClient,
    this.size = 44,
  });

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final resolved = apiClient.resolvePublicUrl(profile.avatarUrl);
    return Container(
      width: size,
      height: size,
      decoration: BoxDecoration(
        shape: BoxShape.circle,
        color: theme.colorScheme.primary.withValues(alpha: 0.14),
        border: Border.all(
          color: theme.colorScheme.outlineVariant.withValues(alpha: 0.5),
        ),
      ),
      clipBehavior: Clip.antiAlias,
      alignment: Alignment.center,
      child: resolved.isNotEmpty
          ? Image.network(
              resolved,
              headers: apiClient.publicHeaders,
              width: size,
              height: size,
              fit: BoxFit.cover,
              errorBuilder: (_, __, ___) => Text(
                profile.initials,
                style: TextStyle(
                  fontSize: size * 0.34,
                  fontWeight: FontWeight.w700,
                  color: theme.colorScheme.primary,
                ),
              ),
            )
          : Text(
              profile.initials,
              style: TextStyle(
                fontSize: size * 0.34,
                fontWeight: FontWeight.w700,
                color: theme.colorScheme.primary,
              ),
            ),
    );
  }
}

/// Opens the Developer Profile card (bottom sheet on mobile, dialog on desktop).
Future<void> showDeveloperProfileSheet(
  BuildContext context, {
  required DeveloperProfileController controller,
}) {
  unawaited(controller.refresh());
  final isWide = MediaQuery.sizeOf(context).width >= 680;
  if (isWide) {
    return showDialog<void>(
      context: context,
      builder: (ctx) => Dialog(
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(18)),
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 440),
          child: Padding(
            padding: const EdgeInsets.all(20),
            child: ListenableBuilder(
              listenable: controller,
              builder: (_, __) => _DeveloperProfileContent(
                profile: controller.profile,
                apiClient: controller.apiClient,
                onClose: () => Navigator.of(ctx).pop(),
              ),
            ),
          ),
        ),
      ),
    );
  }
  return showModalBottomSheet<void>(
    context: context,
    isScrollControlled: true,
    showDragHandle: true,
    builder: (ctx) => SafeArea(
      child: SingleChildScrollView(
        padding: const EdgeInsets.fromLTRB(20, 4, 20, 24),
        child: ListenableBuilder(
          listenable: controller,
          builder: (_, __) => _DeveloperProfileContent(
            profile: controller.profile,
            apiClient: controller.apiClient,
            onClose: () => Navigator.of(ctx).pop(),
          ),
        ),
      ),
    ),
  );
}

class _DeveloperProfileContent extends StatelessWidget {
  final DeveloperProfile profile;
  final LiteAgentApiClient apiClient;
  final VoidCallback onClose;

  const _DeveloperProfileContent({
    required this.profile,
    required this.apiClient,
    required this.onClose,
  });

  Future<void> _openExternal(BuildContext context, String url) async {
    HapticFeedback.selectionClick();
    final ok = await MobileDeviceBridge.openUrl(url);
    if (!ok && context.mounted) {
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text('Could not open link: $url'),
          duration: const Duration(seconds: 2),
        ),
      );
    }
  }

  Future<void> _handlePhoneTap(BuildContext context, String phone) async {
    HapticFeedback.selectionClick();
    if (!kIsWeb && (Platform.isAndroid || Platform.isIOS)) {
      try {
        final ok = await MobileDeviceBridge.dialNumber(phone);
        if (ok) return;
      } catch (_) {}
    }
    await Clipboard.setData(ClipboardData(text: phone));
    if (context.mounted) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(
          content: Text('Contact number copied'),
          duration: Duration(seconds: 2),
        ),
      );
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    if (!profile.shouldDisplay) {
      return Padding(
        padding: const EdgeInsets.symmetric(vertical: 20),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            const Text('Developer profile is currently hidden.'),
            const SizedBox(height: 12),
            TextButton(onPressed: onClose, child: const Text('Close')),
          ],
        ),
      );
    }

    final hasHeader = profile.displayName.isNotEmpty ||
        profile.professionalTitle.isNotEmpty ||
        profile.location.isNotEmpty ||
        profile.avatarUrl.isNotEmpty;

    return Column(
      mainAxisSize: MainAxisSize.min,
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Row(
          children: [
            Text(
              'Developer Profile',
              style: theme.textTheme.titleMedium?.copyWith(fontWeight: FontWeight.w700),
            ),
            const Spacer(),
            IconButton(
              icon: const Icon(Icons.close_rounded, size: 20),
              tooltip: 'Close',
              onPressed: onClose,
            ),
          ],
        ),
        const SizedBox(height: 8),
        if (hasHeader)
          Row(
            children: [
              DeveloperProfileAvatar(profile: profile, apiClient: apiClient, size: 60),
              const SizedBox(width: 14),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    if (profile.displayName.isNotEmpty)
                      Text(
                        profile.displayName,
                        style: theme.textTheme.titleMedium?.copyWith(
                          fontWeight: FontWeight.w700,
                        ),
                      ),
                    if (profile.professionalTitle.isNotEmpty) ...[
                      const SizedBox(height: 2),
                      Text(
                        profile.professionalTitle,
                        style: theme.textTheme.bodySmall?.copyWith(
                          color: theme.colorScheme.primary,
                          fontWeight: FontWeight.w600,
                        ),
                      ),
                    ],
                    if (profile.location.isNotEmpty) ...[
                      const SizedBox(height: 4),
                      Row(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          Icon(
                            Icons.location_on_outlined,
                            size: 14,
                            color: theme.colorScheme.onSurfaceVariant,
                          ),
                          const SizedBox(width: 4),
                          Flexible(
                            child: Text(
                              profile.location,
                              style: theme.textTheme.bodySmall?.copyWith(
                                color: theme.colorScheme.onSurfaceVariant,
                              ),
                            ),
                          ),
                        ],
                      ),
                    ],
                  ],
                ),
              ),
            ],
          ),
        if (profile.bio.isNotEmpty) ...[
          const SizedBox(height: LiteAgentTokens.md),
          Text(
            profile.bio,
            style: theme.textTheme.bodyMedium?.copyWith(height: 1.48),
          ),
        ],
        if (profile.email.isNotEmpty || profile.phone.isNotEmpty) ...[
          const SizedBox(height: LiteAgentTokens.md),
          if (profile.email.isNotEmpty)
            ListTile(
              contentPadding: const EdgeInsets.symmetric(horizontal: 10),
              dense: true,
              shape: RoundedRectangleBorder(
                borderRadius: BorderRadius.circular(LiteAgentTokens.radiusMd),
                side: BorderSide(color: theme.colorScheme.outlineVariant),
              ),
              leading: const Icon(Icons.mail_outline_rounded, size: 18),
              title: Text(profile.email, style: const TextStyle(fontSize: 13.5)),
              trailing: const Icon(Icons.open_in_new_rounded, size: 15),
              onTap: () => _openExternal(context, 'mailto:${profile.email}'),
            ),
          if (profile.email.isNotEmpty && profile.phone.isNotEmpty)
            const SizedBox(height: 8),
          if (profile.phone.isNotEmpty)
            ListTile(
              contentPadding: const EdgeInsets.symmetric(horizontal: 10),
              dense: true,
              shape: RoundedRectangleBorder(
                borderRadius: BorderRadius.circular(LiteAgentTokens.radiusMd),
                side: BorderSide(color: theme.colorScheme.outlineVariant),
              ),
              leading: const Icon(Icons.phone_outlined, size: 18),
              title: Text(profile.phone, style: const TextStyle(fontSize: 13.5)),
              trailing: Icon(
                !kIsWeb && (Platform.isAndroid || Platform.isIOS)
                    ? Icons.call_outlined
                    : Icons.copy_rounded,
                size: 16,
              ),
              onTap: () => _handlePhoneTap(context, profile.phone),
            ),
        ],
        if (profile.socialLinks.isNotEmpty) ...[
          const SizedBox(height: LiteAgentTokens.md),
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              for (final link in profile.socialLinks)
                ActionChip(
                  avatar: Icon(_iconForPlatform(link.platform), size: 16),
                  label: Text(link.label.isNotEmpty ? link.label : link.platform),
                  onPressed: () => _openExternal(context, link.url),
                ),
            ],
          ),
        ],
      ],
    );
  }
}
