import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../../core/theme.dart';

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

class _FormattedTextBlock extends StatelessWidget {
  final String raw;

  const _FormattedTextBlock({required this.raw});

  @override
  Widget build(BuildContext context) {
    final baseStyle = Theme.of(context).textTheme.bodyMedium?.copyWith(
          fontSize: 15,
          height: 1.5,
        ) ??
        const TextStyle(fontSize: 15, height: 1.5);
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final codeBg = isDark ? const Color(0xFF1E293B) : const Color(0xFFE2E8F0);
    final spans = _parseInline(raw, baseStyle, codeBg);
    return SelectableText.rich(TextSpan(children: spans, style: baseStyle));
  }

  List<InlineSpan> _parseInline(String input, TextStyle base, Color codeBg) {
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

      final pattern = RegExp(r'(\*\*[^*]+\*\*|`[^`]+`)');
      var cursor = 0;
      for (final m in pattern.allMatches(line)) {
        if (m.start > cursor) {
          out.add(TextSpan(text: line.substring(cursor, m.start), style: lineStyle));
        }
        final tok = m.group(0)!;
        if (tok.startsWith('**')) {
          out.add(TextSpan(
            text: tok.substring(2, tok.length - 2),
            style: lineStyle.copyWith(fontWeight: FontWeight.w700),
          ));
        } else {
          out.add(TextSpan(
            text: ' ${tok.substring(1, tok.length - 1)} ',
            style: lineStyle.copyWith(
              fontFamily: 'monospace',
              fontSize: 13.5,
              backgroundColor: codeBg,
            ),
          ));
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
