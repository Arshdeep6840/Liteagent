import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:liteagent_app/core/api_client.dart';
import 'package:liteagent_app/features/voice/mobile_wake_service.dart';
import 'package:liteagent_app/features/voice/voice_assistant_screen.dart';
import 'package:liteagent_app/features/voice/voice_controller.dart';

class _SilentAdapter extends LocalVoiceAdapter {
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
  testWidgets('VoiceAssistantScreen renders orb, mute toggle, keyboard input & SSE reply',
      (tester) async {
    final mockHttp = MockClient.streaming((req, _) async {
      if (req.url.path == '/api/v1/chat/stream') {
        final sse = 'event: status\n'
            'data: {"session_id":"s-voice-1"}\n\n'
            'event: token\n'
            'data: {"delta":"4 is the answer."}\n\n'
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
    final voiceService = VoiceService(local: _SilentAdapter());
    final voiceCtrl = MobileVoiceStreamController(
      baseUrlGetter: () => apiClient.baseUrl,
      apiTokenGetter: () => apiClient.apiToken,
      fallbackVoice: voiceService,
      onCommand: (_) {},
    );
    voiceCtrl.setMuted(true); // Keep test deterministic without opening host mic

    String? updatedSession;
    await tester.pumpWidget(
      MaterialApp(
        home: VoiceAssistantScreen(
          apiClient: apiClient,
          voiceController: voiceCtrl,
          voiceService: voiceService,
          onSessionChanged: (sid) => updatedSession = sid,
        ),
      ),
    );
    await tester.pump();

    expect(find.text('Hey Lite'), findsOneWidget);
    expect(find.text('Unmute'), findsOneWidget);
    expect(find.text('Type'), findsOneWidget);
    expect(find.text('Close'), findsOneWidget);

    // Toggle keyboard input and send a command over SSE
    await tester.tap(find.text('Type'));
    await tester.pump();
    await tester.enterText(find.byType(TextField), 'what is 2 plus 2');
    await tester.testTextInput.receiveAction(TextInputAction.send);
    await tester.pump(const Duration(milliseconds: 200));

    expect(find.text('what is 2 plus 2'), findsOneWidget);
    expect(find.text('4 is the answer.'), findsOneWidget);
    expect(updatedSession, 's-voice-1');

    // Open conversation history toggle
    await tester.tap(find.byTooltip('Conversation history'));
    await tester.pump();
    expect(find.text('4 is the answer.'), findsOneWidget);

    // Drain TTS wait timer cleanly
    await tester.pump(const Duration(seconds: 2));
    voiceCtrl.dispose();
    await voiceService.dispose();
  });
}
