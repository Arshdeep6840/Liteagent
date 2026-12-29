import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:liteagent_app/core/api_client.dart';
import 'package:liteagent_app/features/voice/floating_assistant.dart';
import 'package:liteagent_app/features/voice/mobile_wake_service.dart';
import 'package:liteagent_app/features/voice/voice_controller.dart';

class _QuietAdapter extends LocalVoiceAdapter {
  @override
  Future<void> initStt() async {}
  @override
  Future<String?> listen({
    Duration timeout = const Duration(seconds: 30),
    VoicePartialCallback? onPartial,
  }) async =>
      null;
  @override
  Future<void> stopListening() async {}
  @override
  Future<void> unloadStt() async {}
  @override
  Future<void> initTts() async {}
  @override
  Future<bool> speak(String text) async => true;
  @override
  Future<void> stopSpeaking() async {}
  @override
  Future<void> unloadTts() async {}
}

void main() {
  testWidgets(
      'FloatingLiteAgentOverlay opens options, sends typed prompt via SSE, expands & copies',
      (tester) async {
    final mockHttp = MockClient.streaming((req, _) async {
      if (req.url.path == '/api/v1/chat/stream') {
        const sse = 'event: status\n'
            'data: {"session_id":"s-float-1"}\n\n'
            'event: token\n'
            'data: {"delta":"Here is your real answer."}\n\n'
            'event: done\n'
            'data: {"status":"completed"}\n\n';
        return http.StreamedResponse(Stream.value(sse.codeUnits), 200);
      }
      return http.StreamedResponse(Stream.value('{}'.codeUnits), 200);
    });
    final apiClient = LiteAgentApiClient(
      baseUrl: 'http://127.0.0.1:8000',
      apiToken: 'a' * 32,
      client: mockHttp,
    );
    final voiceService = VoiceService(local: _QuietAdapter());
    final voiceCtrl = MobileVoiceStreamController(
      baseUrlGetter: () => apiClient.baseUrl,
      apiTokenGetter: () => apiClient.apiToken,
      fallbackVoice: voiceService,
      onCommand: (_) {},
    );

    String? sid;
    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: FloatingLiteAgentOverlay(
            apiClient: apiClient,
            voiceController: voiceCtrl,
            voiceService: voiceService,
            sessionIdGetter: () => sid,
            onSessionChanged: (s) => sid = s,
          ),
        ),
      ),
    );
    await tester.pump();

    // Tap floating robot button -> Assistant Welcome Panel opens
    await tester.tap(find.bySemanticsLabel('LiteAgent Floating Assistant'));
    await tester.pump(const Duration(milliseconds: 250));
    expect(find.text('How can I help you?'), findsOneWidget);
    expect(find.text('Chat'), findsOneWidget);
    expect(find.text('Voice'), findsOneWidget);
    expect(find.text('Settings'), findsOneWidget);

    // Tap Chat -> inline input appears -> submit real SSE request
    await tester.tap(find.text('Chat'));
    await tester.pump();
    await tester.enterText(find.byType(TextField), 'test question');
    await tester.testTextInput.receiveAction(TextInputAction.done);
    await tester.pump(const Duration(milliseconds: 250));

    expect(find.text('Here is your real answer.'), findsOneWidget);
    expect(find.text('Copy'), findsOneWidget);
    expect(find.text('Share'), findsOneWidget);
    expect(sid, 's-float-1');

    // Expand / collapse toggle
    await tester.tap(find.byTooltip('Expand'));
    await tester.pump(const Duration(milliseconds: 400));
    expect(find.byTooltip('Collapse'), findsOneWidget);

    // Close overlay cleanly
    await tester.tap(find.byTooltip('Close'));
    await tester.pump(const Duration(milliseconds: 400));
    expect(find.text('Here is your real answer.'), findsNothing);

    await tester.pump(const Duration(seconds: 2));
    voiceCtrl.dispose();
    await voiceService.dispose();
  });
}
