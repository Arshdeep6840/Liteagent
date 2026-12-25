import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:crypto/crypto.dart';
import 'package:http/http.dart' as http;
import 'package:path/path.dart' as p;
import 'package:path_provider/path_provider.dart';

import 'local_llm.dart';

class OfflineModelPreset {
  final String name;
  final String filename;
  final String url;
  final String? sha256;

  const OfflineModelPreset({
    required this.name,
    required this.filename,
    required this.url,
    this.sha256,
  });
}

class _DigestSink implements Sink<Digest> {
  Digest? value;
  @override
  void add(Digest data) => value = data;
  @override
  void close() {}
}

/// Manages local 2B-4B GGUF weights under `<appDocumentsDir>/models/` without
/// ever touching flutter_secure_storage.
class OfflineModelManager {
  static const int headroomBytes = 512 * 1024 * 1024; // 512 MB safety headroom
  static const List<int> ggufMagic = [0x47, 0x47, 0x55, 0x46]; // "GGUF"

  static const List<OfflineModelPreset> presets = [
    OfflineModelPreset(
      name: 'Qwen 2.5 3B Instruct (Q4_K_M)',
      filename: 'qwen2.5-3b-instruct-q4_k_m.gguf',
      url: 'https://huggingface.co/Qwen/Qwen2.5-3B-Instruct-GGUF/resolve/main/qwen2.5-3b-instruct-q4_k_m.gguf',
    ),
    OfflineModelPreset(
      name: 'Llama 3.2 3B Instruct (Q4_K_M)',
      filename: 'llama-3.2-3b-instruct-q4_k_m.gguf',
      url: 'https://huggingface.co/bartowski/Llama-3.2-3B-Instruct-GGUF/resolve/main/Llama-3.2-3B-Instruct-Q4_K_M.gguf',
    ),
  ];

  final Future<Directory> Function() _modelsDirProvider;
  final Future<int> Function(Directory dir) _freeBytesProvider;
  final http.Client _client;
  final OfflineLocalLlmService? localLlm;

  bool _cancelled = false;
  String? _activeModelPath;

  OfflineModelManager({
    Future<Directory> Function()? modelsDirProvider,
    Future<int> Function(Directory dir)? freeBytesProvider,
    http.Client? client,
    this.localLlm,
  })  : _modelsDirProvider = modelsDirProvider ?? _defaultModelsDir,
        _freeBytesProvider = freeBytesProvider ?? _defaultFreeBytes,
        _client = client ?? http.Client();

  String? get activeModelPath => _activeModelPath;

  static Future<Directory> _defaultModelsDir() async {
    final docs = await getApplicationDocumentsDirectory();
    final dir = Directory(p.join(docs.path, 'models'));
    if (!await dir.exists()) await dir.create(recursive: true);
    return dir;
  }

  static Future<int> _defaultFreeBytes(Directory dir) async {
    if (Platform.isLinux || Platform.isMacOS || Platform.isAndroid) {
      try {
        final res = await Process.run('df', ['-Pk', dir.path]);
        if (res.exitCode == 0) {
          final lines = res.stdout.toString().trim().splitlines();
          if (lines.length >= 2) {
            final cols = lines.last.trim().split(RegExp(r'\s+'));
            if (cols.length >= 4) {
              return (int.tryParse(cols[3]) ?? 0) * 1024;
            }
          }
        }
      } catch (_) {}
    }
    return 10 * 1024 * 1024 * 1024;
  }

  Future<File> _prefsFile() async {
    final dir = await _modelsDirProvider();
    return File(p.join(dir.path, 'models_prefs.json'));
  }

  Future<void> _saveActivePref(String? path) async {
    final f = await _prefsFile();
    await f.writeAsString(jsonEncode({'active_model_path': path}));
  }

  Future<String?> loadActivePref() async {
    final f = await _prefsFile();
    if (!await f.exists()) return null;
    try {
      final data = jsonDecode(await f.readAsString()) as Map<String, dynamic>;
      _activeModelPath = data['active_model_path'] as String?;
      return _activeModelPath;
    } catch (_) {
      return null;
    }
  }

  Future<List<File>> listModels() async {
    final dir = await _modelsDirProvider();
    if (!await dir.exists()) return [];
    final entries = await dir.list().toList();
    return entries
        .whereType<File>()
        .where((f) => f.path.toLowerCase().endsWith('.gguf'))
        .toList();
  }

  Future<bool> hasValidGgufMagic(File file) async {
    if (!await file.exists()) return false;
    final raf = await file.open();
    try {
      final header = await raf.read(4);
      if (header.length < 4) return false;
      for (var i = 0; i < 4; i++) {
        if (header[i] != ggufMagic[i]) return false;
      }
      return true;
    } finally {
      await raf.close();
    }
  }

  Future<File> importLocalFile(File sourceFile) async {
    if (!sourceFile.path.toLowerCase().endsWith('.gguf')) {
      throw ArgumentError('Only .gguf files are supported.');
    }
    if (!await hasValidGgufMagic(sourceFile)) {
      throw ArgumentError('Invalid GGUF file: missing 4-byte GGUF magic header.');
    }
    final dir = await _modelsDirProvider();
    final dest = File(p.join(dir.path, p.basename(sourceFile.path)));
    if (sourceFile.path != dest.path) {
      await sourceFile.copy(dest.path);
    }
    return dest;
  }

  void cancelDownload() {
    _cancelled = true;
  }

  Future<File> downloadModel({
    required Uri url,
    required String filename,
    String? expectedSha256,
    void Function(int bytesReceived, int totalBytes)? onProgress,
  }) async {
    if (url.scheme.toLowerCase() != 'https') {
      throw ArgumentError('Only HTTPS model URLs are permitted.');
    }
    if (!filename.toLowerCase().endsWith('.gguf')) {
      throw ArgumentError('Model filename must end with .gguf.');
    }

    _cancelled = false;
    final dir = await _modelsDirProvider();
    final partFile = File(p.join(dir.path, '$filename.part'));
    final finalFile = File(p.join(dir.path, filename));
    if (await partFile.exists()) await partFile.delete();

    final req = http.Request('GET', url);
    final streamed = await _client.send(req);
    if (streamed.statusCode < 200 || streamed.statusCode >= 300) {
      throw Exception('Download failed (HTTP ${streamed.statusCode})');
    }

    final totalBytes = streamed.contentLength ?? 0;
    final freeBytes = await _freeBytesProvider(dir);
    if (totalBytes > 0 && freeBytes < totalBytes + headroomBytes) {
      throw Exception(
        'Insufficient storage: need ${((totalBytes + headroomBytes) / (1024 * 1024)).ceil()} MB free.',
      );
    }

    final sink = partFile.openWrite();
    final digestSink = _DigestSink();
    final hasher = sha256.startChunkedConversion(digestSink);
    var received = 0;

    try {
      await for (final chunk in streamed.stream) {
        if (_cancelled) {
          throw Exception('Download cancelled.');
        }
        sink.add(chunk);
        hasher.add(chunk);
        received += chunk.length;
        onProgress?.call(received, totalBytes);
      }
      await sink.flush();
      await sink.close();
      hasher.close();

      if (expectedSha256 != null && expectedSha256.trim().isNotEmpty) {
        final actual = digestSink.value.toString().toLowerCase();
        if (actual != expectedSha256.trim().toLowerCase()) {
          throw Exception('SHA-256 checksum mismatch (got $actual).');
        }
      }

      if (await finalFile.exists()) await finalFile.delete();
      return await partFile.rename(finalFile.path);
    } catch (_) {
      await sink.close();
      if (await partFile.exists()) await partFile.delete();
      rethrow;
    }
  }

  Future<void> activateModel(String path) async {
    await localLlm?.disposeWeights();
    _activeModelPath = path;
    await _saveActivePref(path);
  }

  Future<void> deleteModel(String path) async {
    if (_activeModelPath == path) {
      await localLlm?.disposeWeights();
      _activeModelPath = null;
      await _saveActivePref(null);
    }
    final f = File(path);
    if (await f.exists()) await f.delete();
  }
}

extension _LinesExt on String {
  List<String> splitlines() => split(RegExp(r'\r?\n'));
}
