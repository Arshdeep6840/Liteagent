import 'package:flutter/gestures.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:liteagent_app/features/common/ui_components.dart';
import 'package:liteagent_app/features/device_control/mobile_bridge.dart';

void _collectLinkSpans(InlineSpan span, List<TextSpan> out) {
  if (span is TextSpan) {
    if (span.recognizer is TapGestureRecognizer) {
      out.add(span);
    }
    final children = span.children;
    if (children != null) {
      for (final child in children) {
        _collectLinkSpans(child, out);
      }
    }
  }
}

void main() {
  test('sanitizeSafeUrl allows http/https/mailto and blocks unsafe schemes', () {
    expect(
      MobileDeviceBridge.sanitizeSafeUrl('https://docs.python.org/3/'),
      'https://docs.python.org/3/',
    );
    expect(
      MobileDeviceBridge.sanitizeSafeUrl('http://example.com/search?a=1&b=2'),
      'http://example.com/search?a=1&b=2',
    );
    expect(
      MobileDeviceBridge.sanitizeSafeUrl('mailto:help@example.com'),
      'mailto:help@example.com',
    );
    expect(MobileDeviceBridge.sanitizeSafeUrl('javascript:alert(1)'), isNull);
    expect(MobileDeviceBridge.sanitizeSafeUrl('file:///etc/passwd'), isNull);
    expect(MobileDeviceBridge.sanitizeSafeUrl('content://contacts/people'), isNull);
    expect(MobileDeviceBridge.sanitizeSafeUrl('data:text/html,hi'), isNull);
    expect(MobileDeviceBridge.sanitizeSafeUrl('https://'), isNull);
    expect(MobileDeviceBridge.sanitizeSafeUrl('https://bad url.com'), isNull);
    expect(MobileDeviceBridge.sanitizeSafeUrl(''), isNull);
  });

  testWidgets('RichMessageView renders clickable Markdown, bold, and bare links safely',
      (tester) async {
    final opened = <String>[];
    MobileDeviceBridge.debugUrlLauncher = (url) async {
      opened.add(url);
      return true;
    };
    addTearDown(() {
      MobileDeviceBridge.debugUrlLauncher = null;
    });

    await tester.pumpWidget(
      const MaterialApp(
        home: Scaffold(
          body: RichMessageView(
            text: 'Check [Python Docs](https://docs.python.org/3/), '
                '**[Wiki](https://en.wikipedia.org/wiki/Python_(programming_language))**, '
                'bare https://example.com/info., '
                'code `https://not-a-link.test`, '
                'and unsafe [bad](javascript:alert(1)).',
          ),
        ),
      ),
    );

    final selectable = tester.widget<SelectableText>(find.byType(SelectableText));
    final links = <TextSpan>[];
    _collectLinkSpans(selectable.textSpan!, links);

    expect(
      links.map((s) => s.text).toList(),
      [
        'Python Docs',
        'Wiki',
        'https://example.com/info',
      ],
    );

    // Every link span should show a click cursor and underline decoration.
    for (final span in links) {
      expect(span.mouseCursor, SystemMouseCursors.click);
      expect(span.style?.decoration, TextDecoration.underline);
    }

    // Triggering tap handlers opens sanitized URLs through MobileDeviceBridge.
    for (final span in links) {
      (span.recognizer! as TapGestureRecognizer).onTap!();
      await tester.pump();
    }

    expect(opened, [
      'https://docs.python.org/3/',
      'https://en.wikipedia.org/wiki/Python_(programming_language)',
      'https://example.com/info',
    ]);
  });

  testWidgets('LinkifiedSelectableText linkifies bare URLs in user bubbles',
      (tester) async {
    await tester.pumpWidget(
      const MaterialApp(
        home: Scaffold(
          body: LinkifiedSelectableText(
            text: 'Open https://youtube.com/watch?v=abc123.',
            style: TextStyle(color: Colors.white),
            linkColor: Colors.white,
          ),
        ),
      ),
    );

    final selectable = tester.widget<SelectableText>(find.byType(SelectableText));
    final links = <TextSpan>[];
    _collectLinkSpans(selectable.textSpan!, links);

    expect(links.length, 1);
    expect(links.first.text, 'https://youtube.com/watch?v=abc123');
    expect(links.first.style?.decoration, TextDecoration.underline);
    expect(links.first.mouseCursor, SystemMouseCursors.click);
  });
}
