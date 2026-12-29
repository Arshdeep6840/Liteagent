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
  final int contextSize;

  const OfflineModelPreset({
    required this.name,
    required this.filename,
    required this.url,
    this.sha256,
    this.contextSize = OfflineModelManager.defaultContextSize,
  });
}

class _DigestSink implements Sink<Digest> {
  Digest? value;
  @override
  void add(Digest data) => value = data;
  @override
  void close() {}
}

class DownloadCancelledException implements Exception {
  const DownloadCancelledException();

  @override
  String toString() => 'Download cancelled.';
}

/// Manages local quantized GGUF weights under `<appDocumentsDir>/models/` without
/// ever touching flutter_secure_storage. Downloads are independent from model loading,
/// resumable with HTTP Range requests, and verify SHA-256 before atomic rename.
class OfflineModelManager {
  static const int headroomBytes = 512 * 1024 * 1024; // 512 MB safety headroom
  static const List<int> allowedContextSizes = [2048, 4096];
  static const int defaultContextSize = 2048;
  static const List<int> ggufMagic = [0x47, 0x47, 0x55, 0x46]; // "GGUF"

  static const List<OfflineModelPreset> presets = [
    OfflineModelPreset(
      name: 'Qwen 3 1.7B Instruct (Q4_K_M)',
      filename: 'Qwen3-1.7B-Q4_K_M.gguf',
      url:
          'https://huggingface.co/unsloth/Qwen3-1.7B-GGUF/resolve/main/Qwen3-1.7B-Q4_K_M.gguf',
      contextSize: 2048,
    ),
    OfflineModelPreset(
      name: 'Qwen 2.5 3B Instruct (Q4_K_M)',
      filename: 'qwen2.5-3b-instruct-q4_k_m.gguf',
      url:
          'https://huggingface.co/Qwen/Qwen2.5-3B-Instruct-GGUF/resolve/main/qwen2.5-3b-instruct-q4_k_m.gguf',
    ),
    OfflineModelPreset(
      name: 'Llama 3.2 3B Instruct (Q4_K_M)',
      filename: 'llama-3.2-3b-instruct-q4_k_m.gguf',
      url:
          'https://huggingface.co/bartowski/Llama-3.2-3B-Instruct-GGUF/resolve/main/Llama-3.2-3B-Instruct-Q4_K_M.gguf',
    ),
  ];

  final Future<Directory> Function() _modelsDirProvider;
  final Future<int> Function(Directory dir) _freeBytesProvider;
  final http.Client _client;
  OfflineLocalLlmService? localLlm;

  bool _cancelled = false;
  String? _activeModelPath;
  int _activeContextSize = defaultContextSize;

  OfflineModelManager({
    Future<Directory> Function()? modelsDirProvider,
    Future<int> Function(Directory dir)? freeBytesProvider,
    http.Client? client,
    this.localLlm,
  })  : _modelsDirProvider = modelsDirProvider ?? _defaultModelsDir,
        _freeBytesProvider = freeBytesProvider ?? _defaultFreeBytes,
        _client = client ?? http.Client();

  String? get activeModelPath => _activeModelPath;
  int get activeContextSize => _activeContextSize;

  static void validateContextSize(int contextSize) {
    if (!allowedContextSizes.contains(contextSize)) {
      throw ArgumentError(
        'Unsupported context size $contextSize; use one of $allowedContextSizes.',
      );
    }
  }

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

  Future<void> _savePrefs() async {
    final f = await _prefsFile();
    await f.writeAsString(jsonEncode({
      'active_model_path': _activeModelPath,
      'active_context_size': _activeContextSize,
    }));
  }

  Future<String?> loadActivePref() async {
    final f = await _prefsFile();
    if (!await f.exists()) return null;
    try {
      final data = jsonDecode(await f.readAsString()) as Map<String, dynamic>;
      _activeModelPath = data['active_model_path'] as String?;
      final size = (data['active_context_size'] as num?)?.toInt();
      _activeContextSize = size != null && allowedContextSizes.contains(size)
          ? size
          : defaultContextSize;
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

  Future<String?> _fileSha256(File file) async {
    final digestSink = _DigestSink();
    final hasher = sha256.startChunkedConversion(digestSink);
    await for (final chunk in file.openRead()) {
      hasher.add(chunk);
    }
    hasher.close();
    return digestSink.value?.toString().toLowerCase();
  }

  Future<void> _seedHasherFromFile(
    File file,
    void Function(List<int> chunk) hasherAdd,
  ) async {
    await for (final chunk in file.openRead()) {
      hasherAdd(chunk);
    }
  }

  int? _totalFromContentRange(String? header, int existingLength) {
    if (header == null) return null;
    final match = RegExp(r'/(\d+)$').firstMatch(header.trim());
    if (match != null) return int.tryParse(match.group(1)!);
    return null;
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
    final expected = expectedSha256?.trim().toLowerCase();

    if (await finalFile.exists()) {
      if (expected == null || expected.isEmpty) {
        return finalFile;
      }
      final existingHash = await _fileSha256(finalFile);
      if (existingHash == expected) return finalFile;
      await finalFile.delete();
    }

    var existingLength = await partFile.exists() ? await partFile.length() : 0;
    final req = http.Request('GET', url);
    if (existingLength > 0) {
      req.headers['Range'] = 'bytes=$existingLength-';
    }
    final streamed = await _client.send(req);

    var append = existingLength > 0 && streamed.statusCode == 206;
    final completedResponse = existingLength > 0 && streamed.statusCode == 416;
    if (!completedResponse &&
        streamed.statusCode != 200 &&
        !(streamed.statusCode == 206 && existingLength > 0)) {
      await streamed.stream.drain<void>();
      throw Exception('Download failed (HTTP ${streamed.statusCode})');
    }

    if (completedResponse) {
      await streamed.stream.drain<void>();
      return _finalizePartFile(
        partFile: partFile,
        finalFile: finalFile,
        expectedSha256: expected,
      );
    }

    if (!append) {
      // Server ignored Range or this is a fresh download; restart from byte 0.
      existingLength = 0;
    }

    final int totalBytes;
    if (append) {
      totalBytes = _totalFromContentRange(streamed.headers['content-range'], existingLength) ??
          (streamed.contentLength != null && streamed.contentLength! >= 0
              ? existingLength + streamed.contentLength!
              : 0);
    } else {
      totalBytes = streamed.contentLength ?? -1;
    }

    final freeBytes = await _freeBytesProvider(dir);
    if (totalBytes > 0) {
      final remaining = totalBytes - existingLength;
      if (freeBytes < remaining + headroomBytes) {
        await streamed.stream.drain<void>();
        throw Exception(
          'Insufficient storage: need ${((remaining + headroomBytes) / (1024 * 1024)).ceil()} MB free.',
        );
      }
    }

    final digestSink = _DigestSink();
    final hasher = sha256.startChunkedConversion(digestSink);
    var received = existingLength;
    if (append && existingLength > 0) {
      await _seedHasherFromFile(partFile, hasher.add);
    }

    final sink = append
        ? partFile.openWrite(mode: FileMode.append)
        : partFile.openWrite(mode: FileMode.write);

    try {
      await for (final chunk in streamed.stream) {
        if (_cancelled) {
          throw const DownloadCancelledException();
        }
        sink.add(chunk);
        hasher.add(chunk);
        received += chunk.length;
        onProgress?.call(received, totalBytes > 0 ? totalBytes : 0);
      }
      await sink.flush();
      await sink.close();
      hasher.close();

      if (expected != null && expected.isNotEmpty) {
        final actual = digestSink.value.toString().toLowerCase();
        if (actual != expected) {
          if (await partFile.exists()) await partFile.delete();
          throw Exception('SHA-256 checksum mismatch (got $actual).');
        }
      }

      if (await finalFile.exists()) await finalFile.delete();
      return await partFile.rename(finalFile.path);
    } catch (e) {
      try {
        await sink.flush();
        await sink.close();
      } catch (_) {}
      if (e is DownloadCancelledException) {
        // Keep the partial file so the next download call resumes via Range.
      }
      rethrow;
    }
  }

  Future<File> _finalizePartFile({
    required File partFile,
    required File finalFile,
    required String? expectedSha256,
  }) async {
    if (!await partFile.exists()) {
      throw Exception('Partial download file is missing.');
    }
    if (expectedSha256 != null && expectedSha256.isNotEmpty) {
      final actual = await _fileSha256(partFile);
      if (actual != expectedSha256) {
        await partFile.delete();
        throw Exception('SHA-256 checksum mismatch (got $actual).');
      }
    }
    if (await finalFile.exists()) await finalFile.delete();
    return partFile.rename(finalFile.path);
  }

  Future<void> activateModel(String path, {int? contextSize}) async {
    final nextSize = contextSize ?? _activeContextSize;
    validateContextSize(nextSize);
    await localLlm?.disposeWeights();
    await localLlm?.setContextSize(nextSize);
    _activeModelPath = path;
    _activeContextSize = nextSize;
    await _savePrefs();
  }

  Future<void> setActiveContextSize(int contextSize) async {
    validateContextSize(contextSize);
    await localLlm?.disposeWeights();
    await localLlm?.setContextSize(contextSize);
    _activeContextSize = contextSize;
    await _savePrefs();
  }

  Future<void> deleteModel(String path) async {
    if (_activeModelPath == path) {
      await localLlm?.disposeWeights();
      _activeModelPath = null;
      await _savePrefs();
    }
    final f = File(path);
    if (await f.exists()) await f.delete();
  }
}

extension _LinesExt on String {
  List<String> splitlines() => split(RegExp(r'\r?\n'));
}
