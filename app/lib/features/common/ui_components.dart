import 'package:flutter/gestures.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../../core/theme.dart';
import '../device_control/mobile_bridge.dart';

/// Distinct AI generation states shown above the composer during runs.
class GenerationStatusPill extends StatelessWidget {
  final String label;
  final IconData icon;
  final Color? color;

  const GenerationStatusPill({
    super.key,
    required this.label,
    required this.icon,
    this.color,
  });

  @override
  Widget build(BuildContext context) {
    final tint = color ?? Theme.of(context).colorScheme.primary;
    return Semantics(
      liveRegion: true,
      label: label,
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
        decoration: BoxDecoration(
          color: tint.withValues(alpha: 0.12),
          borderRadius: BorderRadius.circular(999),
          border: Border.all(color: tint.withValues(alpha: 0.35)),
        ),
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            Icon(icon, size: 14, color: tint),
            const SizedBox(width: 6),
            Text(
              label,
              style: TextStyle(fontSize: 12, fontWeight: FontWeight.w600, color: tint),
            ),
          ],
        ),
      ),
    );
  }
}

/// Reusable empty state placeholder with icon, title, subtitle, and optional action.
class EmptyStateView extends StatelessWidget {
  final IconData icon;
  final String title;
  final String subtitle;
  final Widget? action;

  const EmptyStateView({
    super.key,
    required this.icon,
    required this.title,
    required this.subtitle,
    this.action,
  });

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Center(
      child: Padding(
        padding: const EdgeInsets.all(LiteAgentTokens.xl),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Container(
              width: 52,
              height: 52,
              decoration: BoxDecoration(
                color: theme.colorScheme.primary.withValues(alpha: 0.12),
                borderRadius: BorderRadius.circular(16),
              ),
              child: Icon(icon, size: 26, color: theme.colorScheme.primary),
            ),
            const SizedBox(height: LiteAgentTokens.md),
            Text(
              title,
              textAlign: TextAlign.center,
              style: theme.textTheme.titleMedium?.copyWith(fontWeight: FontWeight.w600),
            ),
            const SizedBox(height: 6),
            Text(
              subtitle,
              textAlign: TextAlign.center,
              style: theme.textTheme.bodyMedium?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
              ),
            ),
            if (action != null) ...[
              const SizedBox(height: LiteAgentTokens.lg),
              action!,
            ],
          ],
        ),
      ),
    );
  }
}

/// Inline error card with retry action (avoids unhandled exceptions or blank screens).
class ErrorBannerView extends StatelessWidget {
  final String message;
  final VoidCallback? onRetry;

  const ErrorBannerView({super.key, required this.message, this.onRetry});

  @override
  Widget build(BuildContext context) {
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(LiteAgentTokens.md),
      decoration: BoxDecoration(
        color: LiteAgentTokens.danger.withValues(alpha: 0.1),
        borderRadius: BorderRadius.circular(LiteAgentTokens.radiusMd),
        border: Border.all(color: LiteAgentTokens.danger.withValues(alpha: 0.35)),
      ),
      child: Row(
        children: [
          const Icon(Icons.error_outline, color: LiteAgentTokens.danger, size: 20),
          const SizedBox(width: 10),
          Expanded(
            child: Text(
              message,
              style: const TextStyle(fontSize: 13),
              maxLines: 3,
              overflow: TextOverflow.ellipsis,
            ),
          ),
          if (onRetry != null)
            TextButton(onPressed: onRetry, child: const Text('Retry')),
        ],
      ),
    );
  }
}

/// Lightweight zero-dependency Markdown renderer supporting headings, bold,
/// inline code, bullet lists, and fenced code blocks with one-tap copy.
class RichMessageView extends StatelessWidget {
  final String text;

  const RichMessageView({super.key, required this.text});

  @override
  Widget build(BuildContext context) {
    final segments = _splitCodeBlocks(text);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        for (final seg in segments)
          if (seg.isCode)
            _CodeBlockCard(language: seg.lang, code: seg.content)
          else if (seg.content.trim().isNotEmpty)
            Padding(
              padding: const EdgeInsets.only(bottom: 4),
              child: _FormattedTextBlock(raw: seg.content),
            ),
      ],
    );
  }

  List<_MdSegment> _splitCodeBlocks(String input) {
    final out = <_MdSegment>[];
    final regex = RegExp(r'```([a-zA-Z0-9_+-]*)\n?([\s\S]*?)```');
    var cursor = 0;
    for (final match in regex.allMatches(input)) {
      if (match.start > cursor) {
        out.add(_MdSegment(false, '', input.substring(cursor, match.start)));
      }
      out.add(_MdSegment(true, match.group(1) ?? '', (match.group(2) ?? '').trimRight()));
      cursor = match.end;
    }
    if (cursor < input.length) {
      out.add(_MdSegment(false, '', input.substring(cursor)));
    }
    return out;
  }
}

class _MdSegment {
  final bool isCode;
  final String lang;
  final String content;

  const _MdSegment(this.isCode, this.lang, this.content);
}

class _CodeBlockCard extends StatelessWidget {
  final String language;
  final String code;

  const _CodeBlockCard({required this.language, required this.code});

  @override
  Widget build(BuildContext context) {
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final bg = isDark ? const Color(0xFF020617) : const Color(0xFF0F172A);
    return Container(
      width: double.infinity,
      margin: const EdgeInsets.symmetric(vertical: 8),
      decoration: BoxDecoration(
        color: bg,
        borderRadius: BorderRadius.circular(LiteAgentTokens.radiusMd),
        border: Border.all(color: const Color(0xFF334155)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Padding(
            padding: const EdgeInsets.fromLTRB(12, 6, 6, 4),
            child: Row(
              children: [
                Text(
                  language.isEmpty ? 'code' : language,
                  style: const TextStyle(
                    fontSize: 11,
                    color: Color(0xFF94A3B8),
                    fontFamily: 'monospace',
                  ),
                ),
                const Spacer(),
                TextButton.icon(
                  style: TextButton.styleFrom(
                    foregroundColor: const Color(0xFFCBD5E1),
                    visualDensity: VisualDensity.compact,
                  ),
                  onPressed: () {
                    Clipboard.setData(ClipboardData(text: code));
                    HapticFeedback.selectionClick();
                    ScaffoldMessenger.of(context).showSnackBar(
                      const SnackBar(
                        content: Text('Code copied'),
                        duration: Duration(seconds: 1),
                      ),
                    );
                  },
                  icon: const Icon(Icons.copy_rounded, size: 14),
                  label: const Text('Copy', style: TextStyle(fontSize: 11)),
                ),
              ],
            ),
          ),
          const Divider(height: 1, color: Color(0xFF1E293B)),
          SingleChildScrollView(
            scrollDirection: Axis.horizontal,
            padding: const EdgeInsets.all(12),
            child: SelectableText(
              code,
              style: const TextStyle(
                fontFamily: 'monospace',
                fontSize: 13,
                height: 1.45,
                color: Color(0xFFE2E8F0),
              ),
            ),
          ),
        ],
      ),
    );
  }
}

/// Strips trailing sentence punctuation and unmatched closing brackets from bare URLs.
(String url, String trailing) _splitTrailingUrlPunctuation(String raw) {
  var url = raw;
  var trailing = '';
  while (url.isNotEmpty) {
    final last = url[url.length - 1];
    if ('.,;:!?\'"'.contains(last)) {
      trailing = last + trailing;
      url = url.substring(0, url.length - 1);
      continue;
    }
    if (last == ')') {
      final opens = '('.allMatches(url).length;
      final closes = ')'.allMatches(url).length;
      if (closes > opens) {
        trailing = last + trailing;
        url = url.substring(0, url.length - 1);
        continue;
      }
    }
    if (last == ']') {
      final opens = '['.allMatches(url).length;
      final closes = ']'.allMatches(url).length;
      if (closes > opens) {
        trailing = last + trailing;
        url = url.substring(0, url.length - 1);
        continue;
      }
    }
    break;
  }
  return (url, trailing);
}

Future<void> _openSafeExternalUrl(BuildContext context, String url) async {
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

/// Selectable plain text with clickable `http`/`https`/`mailto` URLs (used in user bubbles).
class LinkifiedSelectableText extends StatefulWidget {
  final String text;
  final TextStyle style;
  final Color? linkColor;

  const LinkifiedSelectableText({
    super.key,
    required this.text,
    required this.style,
    this.linkColor,
  });

  @override
  State<LinkifiedSelectableText> createState() => _LinkifiedSelectableTextState();
}

class _LinkifiedSelectableTextState extends State<LinkifiedSelectableText> {
  static final RegExp _urlRe = RegExp(
    r'(?:https?://[^\s<>]+|mailto:[^\s<>]+)',
    caseSensitive: false,
  );
  final Map<String, TapGestureRecognizer> _recognizers = {};
  Set<String> _activeKeys = const {};

  @override
  void dispose() {
    for (final r in _recognizers.values) {
      r.dispose();
    }
    _recognizers.clear();
    super.dispose();
  }

  TapGestureRecognizer _recognizerFor(String key, String url) {
    final existing = _recognizers[key];
    if (existing != null) return existing;
    final rec = TapGestureRecognizer()..onTap = () => _openSafeExternalUrl(context, url);
    _recognizers[key] = rec;
    return rec;
  }

  void _scheduleCleanup(Set<String> usedKeys) {
    if (_recognizers.length == usedKeys.length &&
        _recognizers.keys.every(usedKeys.contains)) {
      return;
    }
    _activeKeys = usedKeys;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      final stale = _recognizers.keys.where((k) => !_activeKeys.contains(k)).toList();
      for (final k in stale) {
        _recognizers.remove(k)?.dispose();
      }
    });
  }

  @override
  Widget build(BuildContext context) {
    final raw = widget.text;
    if (!raw.contains('://') && !raw.toLowerCase().contains('mailto:')) {
      if (_recognizers.isNotEmpty) _scheduleCleanup(const {});
      return SelectableText(raw, style: widget.style);
    }

    final linkColor = widget.linkColor ?? Theme.of(context).colorScheme.primary;
    final linkStyle = widget.style.copyWith(
      color: linkColor,
      decoration: TextDecoration.underline,
      decorationColor: linkColor.withValues(alpha: 0.75),
    );
    final usedKeys = <String>{};
    final spans = <InlineSpan>[];
    var cursor = 0;
    var matchIdx = 0;

    for (final m in _urlRe.allMatches(raw)) {
      if (m.start > cursor) {
        spans.add(TextSpan(text: raw.substring(cursor, m.start), style: widget.style));
      }
      final (candidate, trailing) = _splitTrailingUrlPunctuation(m.group(0)!);
      final safe = MobileDeviceBridge.sanitizeSafeUrl(candidate);
      if (safe != null) {
        final key = '${matchIdx++}:$safe';
        usedKeys.add(key);
        spans.add(TextSpan(
          text: candidate,
          style: linkStyle,
          mouseCursor: SystemMouseCursors.click,
          recognizer: _recognizerFor(key, safe),
        ));
      } else {
        spans.add(TextSpan(text: candidate, style: widget.style));
      }
      if (trailing.isNotEmpty) {
        spans.add(TextSpan(text: trailing, style: widget.style));
      }
      cursor = m.end;
    }
    if (cursor < raw.length) {
      spans.add(TextSpan(text: raw.substring(cursor), style: widget.style));
    }
    _scheduleCleanup(usedKeys);
    return SelectableText.rich(TextSpan(children: spans, style: widget.style));
  }
}

class _FormattedTextBlock extends StatefulWidget {
  final String raw;

  const _FormattedTextBlock({required this.raw});

  @override
  State<_FormattedTextBlock> createState() => _FormattedTextBlockState();
}

class _FormattedTextBlockState extends State<_FormattedTextBlock> {
  static final RegExp _inlineRe = RegExp(
    r'(`[^`\n]+`|\[([^\]]+)\]\(((?:[^\s()]|\([^\s()]*\))+)\)|\*\*[^*\n]+\*\*|https?://[^\s<>]+|mailto:[^\s<>]+)',
    caseSensitive: false,
  );
  static final RegExp _linkOnlyRe = RegExp(
    r'(\[([^\]]+)\]\(((?:[^\s()]|\([^\s()]*\))+)\)|https?://[^\s<>]+|mailto:[^\s<>]+)',
    caseSensitive: false,
  );

  final Map<String, TapGestureRecognizer> _recognizers = {};
  Set<String> _activeKeys = const {};

  @override
  void dispose() {
    for (final r in _recognizers.values) {
      r.dispose();
    }
    _recognizers.clear();
    super.dispose();
  }

  TapGestureRecognizer _recognizerFor(String key, String url) {
    final existing = _recognizers[key];
    if (existing != null) return existing;
    final rec = TapGestureRecognizer()..onTap = () => _openSafeExternalUrl(context, url);
    _recognizers[key] = rec;
    return rec;
  }

  void _scheduleCleanup(Set<String> usedKeys) {
    if (_recognizers.length == usedKeys.length &&
        _recognizers.keys.every(usedKeys.contains)) {
      return;
    }
    _activeKeys = usedKeys;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      final stale = _recognizers.keys.where((k) => !_activeKeys.contains(k)).toList();
      for (final k in stale) {
        _recognizers.remove(k)?.dispose();
      }
    });
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final baseStyle = theme.textTheme.bodyMedium?.copyWith(
          fontSize: 15,
          height: 1.5,
        ) ??
        const TextStyle(fontSize: 15, height: 1.5);
    final isDark = theme.brightness == Brightness.dark;
    final codeBg = isDark ? const Color(0xFF1E293B) : const Color(0xFFE2E8F0);
    final linkColor = theme.colorScheme.primary;
    final usedKeys = <String>{};
    final spans = _parseInline(widget.raw, baseStyle, codeBg, linkColor, usedKeys);
    _scheduleCleanup(usedKeys);
    return SelectableText.rich(TextSpan(children: spans, style: baseStyle));
  }

  void _appendLinkSpan({
    required List<InlineSpan> out,
    required String label,
    required String rawUrl,
    required TextStyle style,
    required Color linkColor,
    required Set<String> usedKeys,
    required String keyPrefix,
  }) {
    final safe = MobileDeviceBridge.sanitizeSafeUrl(rawUrl);
    if (safe == null) {
      out.add(TextSpan(text: label, style: style));
      return;
    }
    final key = '$keyPrefix:$safe';
    usedKeys.add(key);
    out.add(TextSpan(
      text: label,
      style: style.copyWith(
        color: linkColor,
        decoration: TextDecoration.underline,
        decorationColor: linkColor.withValues(alpha: 0.7),
      ),
      mouseCursor: SystemMouseCursors.click,
      recognizer: _recognizerFor(key, safe),
    ));
  }

  void _appendLinksInText({
    required List<InlineSpan> out,
    required String text,
    required TextStyle style,
    required Color linkColor,
    required Set<String> usedKeys,
    required String keyPrefix,
  }) {
    var cursor = 0;
    var subIdx = 0;
    for (final m in _linkOnlyRe.allMatches(text)) {
      if (m.start > cursor) {
        out.add(TextSpan(text: text.substring(cursor, m.start), style: style));
      }
      final label = m.group(2);
      final href = m.group(3);
      if (label != null && href != null) {
        _appendLinkSpan(
          out: out,
          label: label,
          rawUrl: href,
          style: style,
          linkColor: linkColor,
          usedKeys: usedKeys,
          keyPrefix: '$keyPrefix:s${subIdx++}',
        );
      } else {
        final (candidate, trailing) = _splitTrailingUrlPunctuation(m.group(0)!);
        _appendLinkSpan(
          out: out,
          label: candidate,
          rawUrl: candidate,
          style: style,
          linkColor: linkColor,
          usedKeys: usedKeys,
          keyPrefix: '$keyPrefix:u${subIdx++}',
        );
        if (trailing.isNotEmpty) {
          out.add(TextSpan(text: trailing, style: style));
        }
      }
      cursor = m.end;
    }
    if (cursor < text.length) {
      out.add(TextSpan(text: text.substring(cursor), style: style));
    }
  }

  List<InlineSpan> _parseInline(
    String input,
    TextStyle base,
    Color codeBg,
    Color linkColor,
    Set<String> usedKeys,
  ) {
    final out = <InlineSpan>[];
    final lines = input.split('\n');
    for (var i = 0; i < lines.length; i++) {
      var line = lines[i];
      var lineStyle = base;
      if (line.startsWith('### ')) {
        line = line.substring(4);
        lineStyle = base.copyWith(fontSize: 16, fontWeight: FontWeight.w700);
      } else if (line.startsWith('## ')) {
        line = line.substring(3);
        lineStyle = base.copyWith(fontSize: 17, fontWeight: FontWeight.w700);
      } else if (line.startsWith('# ')) {
        line = line.substring(2);
        lineStyle = base.copyWith(fontSize: 18, fontWeight: FontWeight.w700);
      } else if (line.startsWith('- ') || line.startsWith('* ')) {
        line = '• ${line.substring(2)}';
      }

      var cursor = 0;
      var tokIdx = 0;
      for (final m in _inlineRe.allMatches(line)) {
        if (m.start > cursor) {
          out.add(TextSpan(text: line.substring(cursor, m.start), style: lineStyle));
        }
        final tok = m.group(0)!;
        final label = m.group(2);
        final href = m.group(3);
        if (tok.startsWith('`')) {
          out.add(TextSpan(
            text: ' ${tok.substring(1, tok.length - 1)} ',
            style: lineStyle.copyWith(
              fontFamily: 'monospace',
              fontSize: 13.5,
              backgroundColor: codeBg,
            ),
          ));
        } else if (label != null && href != null) {
          _appendLinkSpan(
            out: out,
            label: label,
            rawUrl: href,
            style: lineStyle,
            linkColor: linkColor,
            usedKeys: usedKeys,
            keyPrefix: 'l$i:t${tokIdx++}',
          );
        } else if (tok.startsWith('**')) {
          final inner = tok.substring(2, tok.length - 2);
          final boldStyle = lineStyle.copyWith(fontWeight: FontWeight.w700);
          _appendLinksInText(
            out: out,
            text: inner,
            style: boldStyle,
            linkColor: linkColor,
            usedKeys: usedKeys,
            keyPrefix: 'l$i:b${tokIdx++}',
          );
        } else {
          final (candidate, trailing) = _splitTrailingUrlPunctuation(tok);
          _appendLinkSpan(
            out: out,
            label: candidate,
            rawUrl: candidate,
            style: lineStyle,
            linkColor: linkColor,
            usedKeys: usedKeys,
            keyPrefix: 'l$i:u${tokIdx++}',
          );
          if (trailing.isNotEmpty) {
            out.add(TextSpan(text: trailing, style: lineStyle));
          }
        }
        cursor = m.end;
      }
      if (cursor < line.length) {
        out.add(TextSpan(text: line.substring(cursor), style: lineStyle));
      }
      if (i < lines.length - 1) out.add(const TextSpan(text: '\n'));
    }
    return out;
  }
}

/// Risk tier pill (T0 / T1 / T2) for tool lists & approval cards.
class RiskTierBadge extends StatelessWidget {
  final int tier;

  const RiskTierBadge({super.key, required this.tier});

  @override
  Widget build(BuildContext context) {
    final color = tier >= 2
        ? LiteAgentTokens.danger
        : (tier == 1 ? LiteAgentTokens.warning : LiteAgentTokens.success);
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
      decoration: BoxDecoration(
        color: color.withValues(alpha: 0.14),
        borderRadius: BorderRadius.circular(999),
      ),
      child: Text(
        'T$tier',
        style: TextStyle(fontSize: 11, fontWeight: FontWeight.w700, color: color),
      ),
    );
  }
}
