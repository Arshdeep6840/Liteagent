import 'dart:async';
import 'dart:convert';
import 'dart:math';

import 'package:path/path.dart' as p;
import 'package:sqflite/sqflite.dart';

const List<String> syncEntityTypes = [
  'conversation',
  'message',
  'memory',
  'task',
  'reminder',
  'preference',
  'document',
];

String nowIso() => DateTime.now().toUtc().toIso8601String();

String normalizeTimestamp(Object? value) {
  final text = value?.toString().trim() ?? '';
  if (text.isEmpty) return nowIso();
  final parsed = DateTime.tryParse(text);
  if (parsed == null) return nowIso();
  return parsed.toUtc().toIso8601String();
}

String newStableId(String prefix) {
  final random = Random.secure();
  final stamp = DateTime.now().toUtc().microsecondsSinceEpoch.toRadixString(36);
  final suffix = List.generate(16, (_) => random.nextInt(16).toRadixString(16)).join();
  return '$prefix-$stamp-$suffix';
}

String entityIdFor(String entityType, Map<String, dynamic> data) {
  if (entityType == 'preference') {
    final key = (data['key'] ?? data['id'] ?? '').toString().trim();
    return key;
  }
  return (data['id'] ?? '').toString().trim();
}

bool isDeletedValue(Object? value) => value == true || value == 1 || value == '1';

int _versionOf(Map<String, dynamic> data) {
  final raw = data['version'];
  if (raw is num) return raw.toInt();
  return int.tryParse('${raw ?? ''}') ?? 1;
}

String _updatedAtOf(Map<String, dynamic> data) {
  final raw = data['updated_at'] ?? data['created_at'];
  return normalizeTimestamp(raw);
}

/// Deterministic LWW comparison ordered by (updated_at, version, device_id).
/// Returns a positive value when [incoming] should replace [local], zero when
/// identical, and a negative value when the local record wins.
int compareLww(Map<String, dynamic> local, Map<String, dynamic> incoming) {
  final localTs = _updatedAtOf(local);
  final incomingTs = _updatedAtOf(incoming);
  var cmp = incomingTs.compareTo(localTs);
  if (cmp != 0) return cmp;
  final localVersion = _versionOf(local);
  final incomingVersion = _versionOf(incoming);
  if (incomingVersion != localVersion) return incomingVersion.compareTo(localVersion);
  final localDevice = (local['device_id'] ?? '').toString();
  final incomingDevice = (incoming['device_id'] ?? '').toString();
  cmp = incomingDevice.compareTo(localDevice);
  if (cmp != 0) return cmp;
  // Content tie-break so concurrent offline writes with identical clocks still converge.
  final localJson = jsonEncode(_stripVolatile(local));
  final incomingJson = jsonEncode(_stripVolatile(incoming));
  return incomingJson.compareTo(localJson);
}

Map<String, dynamic> _stripVolatile(Map<String, dynamic> data) {
  final copy = Map<String, dynamic>.from(data);
  copy.remove('updated_at');
  copy.remove('version');
  copy.remove('device_id');
  return copy;
}

Map<String, dynamic> canonicalizeEntity(
  String entityType,
  Map<String, dynamic> data, {
  String? fallbackId,
}) {
  final copy = Map<String, dynamic>.from(data);
  final id = entityIdFor(entityType, copy);
  if (id.isEmpty) {
    final generated = fallbackId ?? newStableId(entityType.substring(0, 3));
    if (entityType == 'preference') {
      copy['key'] = generated;
    }
    copy['id'] = generated;
  } else if (entityType == 'preference') {
    copy['key'] = id;
    copy['id'] = id;
  }
  copy['created_at'] = normalizeTimestamp(copy['created_at']);
  copy['updated_at'] = normalizeTimestamp(copy['updated_at'] ?? copy['created_at']);
  copy['version'] = _versionOf(copy);
  copy['device_id'] = (copy['device_id'] ?? 'device').toString();
  copy['deleted'] = isDeletedValue(copy['deleted']);
  return copy;
}

class OfflineSyncStore {
  Future<Map<String, dynamic>?> getEntity(String entityType, String id) async =>
      throw UnimplementedError();

  Future<List<Map<String, dynamic>>> listEntities(
    String entityType, {
    bool includeDeleted = false,
  }) async =>
      throw UnimplementedError();

  Future<void> putEntity(
    String entityType,
    String id,
    Map<String, dynamic> data,
  ) async =>
      throw UnimplementedError();

  Future<void> enqueueOutbox({
    required String entityType,
    required String entityId,
    required Map<String, dynamic> data,
    required bool deleted,
    required String deviceId,
  }) async =>
      throw UnimplementedError();

  Future<List<Map<String, dynamic>>> listOutbox() async => throw UnimplementedError();

  Future<void> removeOutbox(int seq) async => throw UnimplementedError();

  Future<void> removeOutboxFor(String entityType, String entityId) async =>
      throw UnimplementedError();

  Future<String?> getMeta(String key) async => throw UnimplementedError();

  Future<void> setMeta(String key, String? value) async => throw UnimplementedError();

  Future<void> close() async {}
}

class InMemoryOfflineSyncStore extends OfflineSyncStore {
  final Map<String, Map<String, Map<String, dynamic>>> _entities = {};
  final List<Map<String, dynamic>> _outbox = [];
  final Map<String, String?> _meta = {};
  int _nextSeq = 1;

  @override
  Future<Map<String, dynamic>?> getEntity(String entityType, String id) async {
    final raw = _entities[entityType]?[id];
    if (raw == null) return null;
    return Map<String, dynamic>.from(jsonDecode(jsonEncode(raw)) as Map);
  }

  @override
  Future<List<Map<String, dynamic>>> listEntities(
    String entityType, {
    bool includeDeleted = false,
  }) async {
    final bucket = _entities[entityType] ?? const <String, Map<String, dynamic>>{};
    final rows = bucket.values
        .where((row) => includeDeleted || !isDeletedValue(row['deleted']))
        .map((row) => Map<String, dynamic>.from(jsonDecode(jsonEncode(row)) as Map))
        .toList();
    rows.sort((a, b) {
      final cmp = _updatedAtOf(a).compareTo(_updatedAtOf(b));
      return cmp != 0 ? cmp : entityIdFor(entityType, a).compareTo(entityIdFor(entityType, b));
    });
    return rows;
  }

  @override
  Future<void> putEntity(String entityType, String id, Map<String, dynamic> data) async {
    _entities.putIfAbsent(entityType, () => {});
    _entities[entityType]![id] =
        Map<String, dynamic>.from(jsonDecode(jsonEncode(data)) as Map);
  }

  @override
  Future<void> enqueueOutbox({
    required String entityType,
    required String entityId,
    required Map<String, dynamic> data,
    required bool deleted,
    required String deviceId,
  }) async {
    final encodedData = jsonEncode(data);
    final encodedDevice = deviceId;
    final existingIndex = _outbox.indexWhere(
      (row) => row['entity_type'] == entityType && row['entity_id'] == entityId,
    );
    if (existingIndex >= 0) {
      final seq = _outbox[existingIndex]['seq'] as int;
      _outbox[existingIndex] = {
        'seq': seq,
        'entity_type': entityType,
        'entity_id': entityId,
        'data_json': encodedData,
        'deleted': deleted ? 1 : 0,
        'device_id': encodedDevice,
        'created_at': nowIso(),
      };
      return;
    }
    _outbox.add({
      'seq': _nextSeq++,
      'entity_type': entityType,
      'entity_id': entityId,
      'data_json': encodedData,
      'deleted': deleted ? 1 : 0,
      'device_id': encodedDevice,
      'created_at': nowIso(),
    });
  }

  @override
  Future<List<Map<String, dynamic>>> listOutbox() async {
    final rows = _outbox.map((row) => Map<String, dynamic>.from(row)).toList();
    rows.sort((a, b) => (a['seq'] as int).compareTo(b['seq'] as int));
    return rows;
  }

  @override
  Future<void> removeOutbox(int seq) async {
    _outbox.removeWhere((row) => row['seq'] == seq);
  }

  @override
  Future<void> removeOutboxFor(String entityType, String entityId) async {
    _outbox.removeWhere(
      (row) => row['entity_type'] == entityType && row['entity_id'] == entityId,
    );
  }

  @override
  Future<String?> getMeta(String key) async => _meta[key];

  @override
  Future<void> setMeta(String key, String? value) async {
    if (value == null) {
      _meta.remove(key);
    } else {
      _meta[key] = value;
    }
  }

  @override
  Future<void> close() async {}
}

/// SQLite-backed canonical local cache + durable outbox. Background sync never
/// touches the local LLM, so reconnects never load model weights.
class SqfliteOfflineSyncStore extends OfflineSyncStore {
  Database? _db;
  final String filename;

  SqfliteOfflineSyncStore({this.filename = 'liteagent_sync.db'});

  Future<Database> _database() async {
    if (_db != null) return _db!;
    final dbDir = await getDatabasesPath();
    final path = p.join(dbDir, filename);
    _db = await openDatabase(
      path,
      version: 1,
      onCreate: (db, version) async {
        await db.execute('''
          CREATE TABLE IF NOT EXISTS local_entities (
            entity_type TEXT NOT NULL,
            entity_id TEXT NOT NULL,
            data_json TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            deleted INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (entity_type, entity_id)
          )
        ''');
        await db.execute(
          'CREATE INDEX IF NOT EXISTS idx_local_entities_type_updated '
          'ON local_entities(entity_type, updated_at)',
        );
        await db.execute('''
          CREATE TABLE IF NOT EXISTS sync_outbox (
            seq INTEGER PRIMARY KEY AUTOINCREMENT,
            entity_type TEXT NOT NULL,
            entity_id TEXT NOT NULL,
            data_json TEXT NOT NULL,
            deleted INTEGER NOT NULL DEFAULT 0,
            device_id TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE(entity_type, entity_id)
          )
        ''');
        await db.execute('''
          CREATE TABLE IF NOT EXISTS sync_meta (
            key TEXT PRIMARY KEY,
            value TEXT
          )
        ''');
      },
    );
    return _db!;
  }

  @override
  Future<Map<String, dynamic>?> getEntity(String entityType, String id) async {
    final db = await _database();
    final rows = await db.query(
      'local_entities',
      where: 'entity_type = ? AND entity_id = ?',
      whereArgs: [entityType, id],
      limit: 1,
    );
    if (rows.isEmpty) return null;
    return Map<String, dynamic>.from(
      jsonDecode(rows.first['data_json'] as String) as Map,
    );
  }

  @override
  Future<List<Map<String, dynamic>>> listEntities(
    String entityType, {
    bool includeDeleted = false,
  }) async {
    final db = await _database();
    final rows = await db.query(
      'local_entities',
      where: includeDeleted ? 'entity_type = ?' : 'entity_type = ? AND deleted = 0',
      whereArgs: [entityType],
      orderBy: 'updated_at ASC, entity_id ASC',
    );
    return rows
        .map(
          (row) => Map<String, dynamic>.from(
            jsonDecode(row['data_json'] as String) as Map,
          ),
        )
        .toList();
  }

  @override
  Future<void> putEntity(String entityType, String id, Map<String, dynamic> data) async {
    final db = await _database();
    await db.insert(
      'local_entities',
      {
        'entity_type': entityType,
        'entity_id': id,
        'data_json': jsonEncode(data),
        'updated_at': _updatedAtOf(data),
        'deleted': isDeletedValue(data['deleted']) ? 1 : 0,
      },
      conflictAlgorithm: ConflictAlgorithm.replace,
    );
  }

  @override
  Future<void> enqueueOutbox({
    required String entityType,
    required String entityId,
    required Map<String, dynamic> data,
    required bool deleted,
    required String deviceId,
  }) async {
    final db = await _database();
    await db.transaction((txn) async {
      final existing = await txn.query(
        'sync_outbox',
        columns: ['seq'],
        where: 'entity_type = ? AND entity_id = ?',
        whereArgs: [entityType, entityId],
        limit: 1,
      );
      final values = {
        'entity_type': entityType,
        'entity_id': entityId,
        'data_json': jsonEncode(data),
        'deleted': deleted ? 1 : 0,
        'device_id': deviceId,
        'created_at': nowIso(),
      };
      if (existing.isNotEmpty) {
        await txn.update(
          'sync_outbox',
          values,
          where: 'seq = ?',
          whereArgs: [existing.first['seq']],
        );
      } else {
        await txn.insert('sync_outbox', values);
      }
    });
  }

  @override
  Future<List<Map<String, dynamic>>> listOutbox() async {
    final db = await _database();
    return db.query('sync_outbox', orderBy: 'seq ASC');
  }

  @override
  Future<void> removeOutbox(int seq) async {
    final db = await _database();
    await db.delete('sync_outbox', where: 'seq = ?', whereArgs: [seq]);
  }

  @override
  Future<void> removeOutboxFor(String entityType, String entityId) async {
    final db = await _database();
    await db.delete(
      'sync_outbox',
      where: 'entity_type = ? AND entity_id = ?',
      whereArgs: [entityType, entityId],
    );
  }

  @override
  Future<String?> getMeta(String key) async {
    final db = await _database();
    final rows = await db.query(
      'sync_meta',
      where: 'key = ?',
      whereArgs: [key],
      limit: 1,
    );
    if (rows.isEmpty) return null;
    return rows.first['value'] as String?;
  }

  @override
  Future<void> setMeta(String key, String? value) async {
    final db = await _database();
    if (value == null) {
      await db.delete('sync_meta', where: 'key = ?', whereArgs: [key]);
    } else {
      await db.insert(
        'sync_meta',
        {'key': key, 'value': value},
        conflictAlgorithm: ConflictAlgorithm.replace,
      );
    }
  }

  Future<void> ping() async {
    await _database();
  }

  @override
  Future<void> close() async {
    await _db?.close();
    _db = null;
  }
}

/// Uses Sqflite where available (Android/iOS/macOS); desktop/web builds without
/// a sqflite implementation fall back to an in-memory canonical store rather
/// than crashing at startup.
Future<OfflineSyncStore> openDefaultOfflineSyncStore() async {
  final store = SqfliteOfflineSyncStore();
  try {
    await store.ping();
    return store;
  } catch (_) {
    await store.close();
    return InMemoryOfflineSyncStore();
  }
}
