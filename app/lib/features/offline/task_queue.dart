import 'package:path/path.dart' as p;
import 'package:sqflite/sqflite.dart';

import '../../core/api_client.dart';

/// Persistence contract for the offline pending_tasks queue (enables unit testing).
abstract class OfflineQueueStore {
  Future<int> insertTask({
    required String clientTaskId,
    required String prompt,
    String? sessionId,
  });
  Future<List<Map<String, dynamic>>> listQueued();
  Future<void> updateStatus(int id, String status);
  Future<void> close();
}

class SqfliteQueueStore implements OfflineQueueStore {
  Database? _db;

  Future<Database> _database() async {
    if (_db != null) return _db!;
    final dbDir = await getDatabasesPath();
    final path = p.join(dbDir, 'liteagent_offline_queue.db');
    _db = await openDatabase(
      path,
      version: 2,
      onCreate: (db, version) async {
        await db.execute('''
          CREATE TABLE IF NOT EXISTS pending_tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            client_task_id TEXT UNIQUE NOT NULL,
            session_id TEXT,
            prompt TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'queued',
            created_at TEXT NOT NULL
          )
        ''');
      },
      onUpgrade: (db, oldVersion, newVersion) async {
        if (oldVersion < 2) {
          await db.execute('DROP TABLE IF EXISTS pending_tasks');
          await db.execute('''
            CREATE TABLE pending_tasks (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              client_task_id TEXT UNIQUE NOT NULL,
              session_id TEXT,
              prompt TEXT NOT NULL,
              status TEXT NOT NULL DEFAULT 'queued',
              created_at TEXT NOT NULL
            )
          ''');
        }
      },
    );
    return _db!;
  }

  @override
  Future<int> insertTask({
    required String clientTaskId,
    required String prompt,
    String? sessionId,
  }) async {
    final db = await _database();
    return db.insert(
      'pending_tasks',
      {
        'client_task_id': clientTaskId,
        'session_id': sessionId,
        'prompt': prompt,
        'status': 'queued',
        'created_at': DateTime.now().toUtc().toIso8601String(),
      },
      conflictAlgorithm: ConflictAlgorithm.ignore,
    );
  }

  @override
  Future<List<Map<String, dynamic>>> listQueued() async {
    final db = await _database();
    return db.query(
      'pending_tasks',
      where: 'status = ?',
      whereArgs: ['queued'],
      orderBy: 'id ASC',
    );
  }

  @override
  Future<void> updateStatus(int id, String status) async {
    final db = await _database();
    await db.update('pending_tasks', {'status': status}, where: 'id = ?', whereArgs: [id]);
  }

  @override
  Future<void> close() async {
    await _db?.close();
    _db = null;
  }
}

/// Local SQLite queue storing deferred Hub-only tasks while offline (FR-004).
class OfflineTaskQueue {
  final OfflineQueueStore _store;
  bool _flushing = false;

  OfflineTaskQueue({OfflineQueueStore? store}) : _store = store ?? SqfliteQueueStore();

  Future<int> enqueue({
    required String prompt,
    String? sessionId,
    String? clientTaskId,
  }) {
    final cid = clientTaskId ?? '${DateTime.now().microsecondsSinceEpoch}_${prompt.hashCode}';
    return _store.insertTask(clientTaskId: cid, prompt: prompt, sessionId: sessionId);
  }

  Future<List<Map<String, dynamic>>> listPending() => _store.listQueued();

  /// Flushes queued tasks in FIFO order once connectivity returns without duplicates.
  Future<int> flushAll(LiteAgentApiClient apiClient) async {
    if (_flushing) return 0;
    _flushing = true;
    var flushed = 0;
    try {
      final rows = await listPending();
      for (final row in rows) {
        final id = row['id'] as int;
        final prompt = row['prompt'] as String;
        final sessionId = row['session_id'] as String?;
        await _store.updateStatus(id, 'syncing');
        try {
          await apiClient.streamChat(prompt: prompt, sessionId: sessionId).drain<void>();
          await _store.updateStatus(id, 'completed');
          flushed += 1;
        } catch (_) {
          await _store.updateStatus(id, 'failed');
          break;
        }
      }
    } finally {
      _flushing = false;
    }
    return flushed;
  }

  Future<void> close() => _store.close();
}
