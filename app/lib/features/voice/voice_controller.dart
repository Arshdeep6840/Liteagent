import 'dart:convert';
import 'dart:typed_data';

import 'package:http/http.dart' as http;

/// Push-to-talk STT and TTS voice client passing Bearer auth and degrading
/// gracefully when optional voice extras are disabled (HTTP 503) on the Hub.
class VoiceLoopClient {
  final String baseUrl;
  final String apiToken;
  final http.Client _client;

  VoiceLoopClient({
    required this.baseUrl,
    required this.apiToken,
    http.Client? client,
  }) : _client = client ?? http.Client();

  String get _cleanBase => baseUrl.replaceAll(RegExp(r'/+$'), '');
  Map<String, String> get _authHeaders => {'Authorization': 'Bearer $apiToken'};

  /// Transcribe recorded audio bytes via POST /api/v1/voice/transcribe.
  /// Returns null when the Hub reports voice extras are disabled (503).
  Future<String?> transcribe({
    required Uint8List audioBytes,
    String filename = 'recording.wav',
  }) async {
    final req = http.MultipartRequest(
      'POST',
      Uri.parse('$_cleanBase/api/v1/voice/transcribe'),
    );
    req.headers.addAll(_authHeaders);
    req.files.add(http.MultipartFile.fromBytes('file', audioBytes, filename: filename));
    final streamed = await _client.send(req);
    if (streamed.statusCode == 503) return null;
    final body = await streamed.stream.bytesToString();
    if (streamed.statusCode < 200 || streamed.statusCode >= 300) {
      throw Exception('STT failed (${streamed.statusCode}): $body');
    }
    final decoded = jsonDecode(body) as Map<String, dynamic>;
    return decoded['text']?.toString();
  }

  /// Synthesize speech WAV bytes via POST /api/v1/voice/speak.
  /// Returns null when the Hub reports voice extras are disabled (503).
  Future<Uint8List?> speak(String text) async {
    final resp = await _client.post(
      Uri.parse('$_cleanBase/api/v1/voice/speak'),
      headers: {..._authHeaders, 'Content-Type': 'application/json'},
      body: jsonEncode({'text': text}),
    );
    if (resp.statusCode == 503) return null;
    if (resp.statusCode < 200 || resp.statusCode >= 300) {
      throw Exception('TTS failed (${resp.statusCode}): ${resp.body}');
    }
    return resp.bodyBytes;
  }

  void dispose() => _client.close();
}
