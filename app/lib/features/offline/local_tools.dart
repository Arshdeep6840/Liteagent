import 'canonical_sync.dart';
import 'sync_service.dart';

class LocalToolValidationException implements Exception {
  final String message;
  const LocalToolValidationException(this.message);

  @override
  String toString() => message;
}

class LocalToolSpec {
  final String name;
  final String description;
  final int riskTier;
  final Map<String, dynamic> inputSchema;
  final String source;
  bool enabled;

  LocalToolSpec({
    required this.name,
    required this.description,
    required this.riskTier,
    required this.inputSchema,
    this.source = 'builtin',
    this.enabled = true,
  });

  Map<String, dynamic> toJson() => {
        'name': name,
        'description': description,
        'risk_tier': riskTier,
        'input_schema': inputSchema,
        'source': source,
        'enabled': enabled,
      };
}

class LocalToolApprovalRequest {
  final String toolName;
  final String description;
  final int riskTier;
  final Map<String, dynamic> args;

  const LocalToolApprovalRequest({
    required this.toolName,
    required this.description,
    required this.riskTier,
    required this.args,
  });
}

class LocalToolResult {
  final String toolName;
  final bool ok;
  final String status;
  final int riskTier;
  final Map<String, dynamic>? output;
  final String? error;

  const LocalToolResult({
    required this.toolName,
    required this.ok,
    required this.status,
    required this.riskTier,
    this.output,
    this.error,
  });

  Map<String, dynamic> toJson() => {
        'tool_name': toolName,
        'ok': ok,
        'status': status,
        'risk_tier': riskTier,
        'output': output,
        'error': error,
      };
}

typedef LocalToolHandler = Future<Map<String, dynamic>> Function(
  Map<String, dynamic> args,
);

/// Model-independent local tool registry + execution gate. Arguments are validated
/// against strict JSON schemas, Tier 2 tools always require explicit app approval,
/// and built-ins persist canonical entities into the shared sync outbox.
class LocalToolRuntime {
  final OfflineSyncService syncService;
  final bool tier1RequireApproval;
  final Map<String, LocalToolSpec> _specs = {};
  final Map<String, LocalToolHandler> _handlers = {};

  LocalToolRuntime({
    required this.syncService,
    this.tier1RequireApproval = true,
  }) {
    _registerBuiltins();
  }

  List<LocalToolSpec> get tools => _specs.values.toList(growable: false);

  LocalToolSpec? specFor(String name) => _specs[name];

  LocalToolSpec registerTool({
    required String name,
    required String description,
    required int riskTier,
    required Map<String, dynamic> inputSchema,
    required LocalToolHandler handler,
  }) {
    final spec = LocalToolSpec(
      name: name,
      description: description,
      riskTier: riskTier,
      inputSchema: inputSchema,
    );
    _specs[name] = spec;
    _handlers[name] = handler;
    return spec;
  }

  void setEnabled(String name, bool enabled) {
    _specs[name]?.enabled = enabled;
  }

  Map<String, dynamic> validateArgs(String name, Map<String, dynamic> args) {
    final spec = _specs[name];
    if (spec == null) {
      throw LocalToolValidationException("Unknown tool '$name'.");
    }
    final normalized = validateJsonSchema(args, spec.inputSchema);
    return Map<String, dynamic>.from(normalized as Map);
  }

  static dynamic validateJsonSchema(dynamic value, Map<String, dynamic> schema, [String path = r'$']) {
    final type = schema['type'];
    if (type != null) {
      final allowed = type is List ? type.cast<String>() : <String>['$type'];
      if (!allowed.any((t) => _matchesType(value, t))) {
        throw LocalToolValidationException(
          'Invalid type at $path: expected $allowed, got ${value.runtimeType}.',
        );
      }
    }
    if (value == null) return null;
    final enumValues = schema['enum'];
    if (enumValues is List && !enumValues.contains(value)) {
      throw LocalToolValidationException('Invalid value at $path: must be one of $enumValues.');
    }
    if (value is String) {
      final minLength = schema['minLength'];
      final maxLength = schema['maxLength'];
      if (minLength is num && value.length < minLength) {
        throw LocalToolValidationException('$path is shorter than $minLength characters.');
      }
      if (maxLength is num && value.length > maxLength) {
        throw LocalToolValidationException('$path is longer than $maxLength characters.');
      }
      return value;
    }
    if (value is num) {
      final minimum = schema['minimum'];
      final maximum = schema['maximum'];
      if (minimum is num && value < minimum) {
        throw LocalToolValidationException('$path must be >= $minimum.');
      }
      if (maximum is num && value > maximum) {
        throw LocalToolValidationException('$path must be <= $maximum.');
      }
      final types = type is List ? type : [type];
      if (types.contains('integer') && !types.contains('number')) {
        if (value is int) return value;
        if (value == value.roundToDouble()) return value.toInt();
        throw LocalToolValidationException('$path must be an integer.');
      }
      return value;
    }
    if (value is List) {
      final itemSchema = schema['items'];
      if (itemSchema is Map) {
        final map = Map<String, dynamic>.from(itemSchema);
        return [
          for (var i = 0; i < value.length; i++)
            validateJsonSchema(value[i], map, '$path[$i]'),
        ];
      }
      return List<dynamic>.from(value);
    }
    if (value is Map) {
      final props = <String, Map<String, dynamic>>{};
      final rawProps = schema['properties'];
      if (rawProps is Map) {
        for (final entry in rawProps.entries) {
          props['${entry.key}'] =
              Map<String, dynamic>.from(entry.value as Map);
        }
      }
      if (schema['additionalProperties'] == false) {
        for (final key in value.keys) {
          if (!props.containsKey('$key')) {
            throw LocalToolValidationException(
              'Unknown argument "$key" at $path (extra fields are not allowed).',
            );
          }
        }
      }
      final required = (schema['required'] as List? ?? const []).map((e) => '$e');
      for (final key in required) {
        if (!value.containsKey(key)) {
          throw LocalToolValidationException('Missing required argument "$key" at $path.');
        }
      }
      final out = <String, dynamic>{};
      for (final entry in value.entries) {
        final key = '${entry.key}';
        final propSchema = props[key];
        if (propSchema != null) {
          out[key] = validateJsonSchema(entry.value, propSchema, '$path.$key');
        } else {
          out[key] = entry.value;
        }
      }
      return out;
    }
    return value;
  }

  static bool _matchesType(dynamic value, String type) {
    switch (type) {
      case 'string':
        return value is String;
      case 'integer':
        return value is int || (value is double && value == value.roundToDouble());
      case 'number':
        return value is num;
      case 'boolean':
        return value is bool;
      case 'object':
        return value is Map;
      case 'array':
        return value is List;
      case 'null':
        return value == null;
      default:
        return true;
    }
  }

  Future<LocalToolResult> execute(
    String name,
    Map<String, dynamic> rawArgs, {
    Future<bool> Function(LocalToolApprovalRequest request)? requestApproval,
  }) async {
    final spec = _specs[name];
    if (spec == null) {
      return LocalToolResult(
        toolName: name,
        ok: false,
        status: 'denied',
        riskTier: 2,
        error: "Unknown tool '$name' was denied (LLM cannot invent tools).",
      );
    }
    if (!spec.enabled) {
      return LocalToolResult(
        toolName: name,
        ok: false,
        status: 'denied',
        riskTier: spec.riskTier,
        error: "Tool '$name' is disabled.",
      );
    }
    Map<String, dynamic> args;
    try {
      args = validateArgs(name, rawArgs);
    } catch (e) {
      return LocalToolResult(
        toolName: name,
        ok: false,
        status: 'failed',
        riskTier: spec.riskTier,
        error: 'Invalid arguments: $e',
      );
    }

    final requiresApproval =
        spec.riskTier >= 2 || (spec.riskTier == 1 && tier1RequireApproval);
    if (requiresApproval) {
      if (requestApproval == null) {
        return LocalToolResult(
          toolName: name,
          ok: false,
          status: 'denied',
          riskTier: spec.riskTier,
          error: "Tool '$name' requires HITL approval (tier ${spec.riskTier}).",
        );
      }
      final granted = await requestApproval(
        LocalToolApprovalRequest(
          toolName: name,
          description: spec.description,
          riskTier: spec.riskTier,
          args: args,
        ),
      );
      if (!granted) {
        return LocalToolResult(
          toolName: name,
          ok: false,
          status: 'denied',
          riskTier: spec.riskTier,
          error: "Tool '$name' was rejected by the user.",
        );
      }
    }

    try {
      final output = await _handlers[name]!(args);
      return LocalToolResult(
        toolName: name,
        ok: true,
        status: 'completed',
        riskTier: spec.riskTier,
        output: output,
      );
    } catch (e) {
      return LocalToolResult(
        toolName: name,
        ok: false,
        status: 'failed',
        riskTier: spec.riskTier,
        error: e.toString(),
      );
    }
  }

  void _registerBuiltins() {
    registerTool(
      name: 'list_tasks',
      description: 'List local tasks, optionally filtered by status.',
      riskTier: 0,
      inputSchema: {
        'type': 'object',
        'properties': {
          'status': {
            'type': ['string', 'null'],
            'enum': ['pending', 'in_progress', 'completed', 'cancelled', null],
          },
          'include_completed': {'type': 'boolean'},
          'limit': {'type': 'integer', 'minimum': 1, 'maximum': 200},
        },
        'required': <String>[],
        'additionalProperties': false,
      },
      handler: (args) async {
        final status = args['status'] as String?;
        final includeCompleted = args['include_completed'] as bool? ?? true;
        final limit = args['limit'] as int? ?? 50;
        final rows = await syncService.listLocal('task');
        final filtered = rows.where((row) {
          if (!includeCompleted && row['status'] == 'completed') return false;
          if (status != null && row['status'] != status) return false;
          return true;
        }).take(limit).toList();
        return {'tasks': filtered, 'count': filtered.length};
      },
    );

    registerTool(
      name: 'create_task',
      description: 'Create a task saved locally and synced to other devices.',
      riskTier: 1,
      inputSchema: {
        'type': 'object',
        'properties': {
          'title': {'type': 'string', 'minLength': 1, 'maxLength': 240},
          'details': {'type': 'string', 'maxLength': 4000},
          'priority': {'type': 'integer', 'minimum': 1, 'maximum': 3},
          'due_at': {'type': ['string', 'null'], 'maxLength': 64},
        },
        'required': ['title'],
        'additionalProperties': false,
      },
      handler: (args) async {
        final id = newStableId('task');
        final task = await syncService.saveLocalEntity('task', {
          'id': id,
          'title': args['title'],
          'details': args['details'] ?? '',
          'status': 'pending',
          'priority': args['priority'] ?? 2,
          'due_at': args['due_at'],
        }, entityId: id);
        return {'task': task};
      },
    );

    registerTool(
      name: 'update_task',
      description: 'Update title, details, status, priority, or due date of a task.',
      riskTier: 1,
      inputSchema: {
        'type': 'object',
        'properties': {
          'task_id': {'type': 'string', 'minLength': 1, 'maxLength': 120},
          'title': {'type': ['string', 'null'], 'minLength': 1, 'maxLength': 240},
          'details': {'type': ['string', 'null'], 'maxLength': 4000},
          'status': {
            'type': ['string', 'null'],
            'enum': ['pending', 'in_progress', 'completed', 'cancelled', null],
          },
          'priority': {'type': ['integer', 'null'], 'minimum': 1, 'maximum': 3},
          'due_at': {'type': ['string', 'null'], 'maxLength': 64},
        },
        'required': ['task_id'],
        'additionalProperties': false,
      },
      handler: (args) async {
        final id = args['task_id'] as String;
        final existing = await syncService.getLocal('task', id);
        if (existing == null || isDeletedValue(existing['deleted'])) {
          throw StateError("Task '$id' not found.");
        }
        final updates = <String, dynamic>{};
        for (final key in ['title', 'details', 'status', 'priority', 'due_at']) {
          if (args.containsKey(key) && args[key] != null) {
            updates[key] = args[key];
          }
        }
        final task = await syncService.saveLocalEntity(
          'task',
          updates,
          entityId: id,
        );
        return {'task': task};
      },
    );

    registerTool(
      name: 'delete_task',
      description: 'Delete a task (always requires user approval).',
      riskTier: 2,
      inputSchema: {
        'type': 'object',
        'properties': {
          'task_id': {'type': 'string', 'minLength': 1, 'maxLength': 120},
        },
        'required': ['task_id'],
        'additionalProperties': false,
      },
      handler: (args) async {
        final id = args['task_id'] as String;
        final deleted = await syncService.deleteLocalEntity('task', id);
        if (!deleted) throw StateError("Task '$id' not found.");
        return {'deleted': true, 'task_id': id};
      },
    );

    registerTool(
      name: 'list_reminders',
      description: 'List local reminders, optionally filtered by status.',
      riskTier: 0,
      inputSchema: {
        'type': 'object',
        'properties': {
          'status': {
            'type': ['string', 'null'],
            'enum': ['scheduled', 'fired', 'dismissed', 'cancelled', null],
          },
          'limit': {'type': 'integer', 'minimum': 1, 'maximum': 200},
        },
        'required': <String>[],
        'additionalProperties': false,
      },
      handler: (args) async {
        final status = args['status'] as String?;
        final limit = args['limit'] as int? ?? 50;
        final rows = await syncService.listLocal('reminder');
        final filtered = rows
            .where((row) => status == null || row['status'] == status)
            .take(limit)
            .toList();
        return {'reminders': filtered, 'count': filtered.length};
      },
    );

    registerTool(
      name: 'create_reminder',
      description: 'Create a reminder with an ISO-8601 date/time.',
      riskTier: 1,
      inputSchema: {
        'type': 'object',
        'properties': {
          'text': {'type': 'string', 'minLength': 1, 'maxLength': 1000},
          'remind_at': {'type': 'string', 'minLength': 1, 'maxLength': 64},
          'task_id': {'type': ['string', 'null'], 'maxLength': 120},
        },
        'required': ['text', 'remind_at'],
        'additionalProperties': false,
      },
      handler: (args) async {
        final id = newStableId('rem');
        final reminder = await syncService.saveLocalEntity('reminder', {
          'id': id,
          'text': args['text'],
          'remind_at': args['remind_at'],
          'task_id': args['task_id'],
          'status': 'scheduled',
        }, entityId: id);
        return {'reminder': reminder};
      },
    );

    registerTool(
      name: 'delete_reminder',
      description: 'Delete a reminder (always requires user approval).',
      riskTier: 2,
      inputSchema: {
        'type': 'object',
        'properties': {
          'reminder_id': {'type': 'string', 'minLength': 1, 'maxLength': 120},
        },
        'required': ['reminder_id'],
        'additionalProperties': false,
      },
      handler: (args) async {
        final id = args['reminder_id'] as String;
        final deleted = await syncService.deleteLocalEntity('reminder', id);
        if (!deleted) throw StateError("Reminder '$id' not found.");
        return {'deleted': true, 'reminder_id': id};
      },
    );

    registerTool(
      name: 'get_preference',
      description: 'Get a synced user preference by key.',
      riskTier: 0,
      inputSchema: {
        'type': 'object',
        'properties': {
          'key': {'type': 'string', 'minLength': 1, 'maxLength': 120},
        },
        'required': ['key'],
        'additionalProperties': false,
      },
      handler: (args) async {
        final key = args['key'] as String;
        final row = await syncService.getLocal('preference', key);
        final exists = row != null && !isDeletedValue(row['deleted']);
        return {'key': key, 'value': exists ? row['value'] : null, 'exists': exists};
      },
    );

    registerTool(
      name: 'set_preference',
      description: 'Set a synced user preference JSON value.',
      riskTier: 1,
      inputSchema: {
        'type': 'object',
        'properties': {
          'key': {'type': 'string', 'minLength': 1, 'maxLength': 120},
          'value': <String, dynamic>{},
        },
        'required': ['key', 'value'],
        'additionalProperties': false,
      },
      handler: (args) async {
        final key = args['key'] as String;
        final row = await syncService.saveLocalEntity(
          'preference',
          {'key': key, 'id': key, 'value': args['value']},
          entityId: key,
        );
        return {'key': key, 'value': row['value'], 'version': row['version']};
      },
    );

    registerTool(
      name: 'save_memory',
      description: 'Save a long-term memory locally and sync it across devices.',
      riskTier: 1,
      inputSchema: {
        'type': 'object',
        'properties': {
          'category': {
            'type': 'string',
            'enum': ['preference', 'profile', 'project', 'constraint', 'fact', 'workflow'],
          },
          'content': {'type': 'string', 'minLength': 3, 'maxLength': 500},
          'pinned': {'type': 'boolean'},
        },
        'required': ['content'],
        'additionalProperties': false,
      },
      handler: (args) async {
        final id = newStableId('memory');
        final row = await syncService.saveLocalEntity('memory', {
          'id': id,
          'category': args['category'] ?? 'preference',
          'content': args['content'],
          'pinned': args['pinned'] ?? false,
          'confidence': 1.0,
          'is_active': true,
          'source_conversation_id': null,
        }, entityId: id);
        return {'memory': row};
      },
    );

    registerTool(
      name: 'search_memory',
      description: 'Search local long-term memories.',
      riskTier: 0,
      inputSchema: {
        'type': 'object',
        'properties': {
          'query': {'type': 'string', 'minLength': 1, 'maxLength': 500},
          'limit': {'type': 'integer', 'minimum': 1, 'maximum': 20},
        },
        'required': ['query'],
        'additionalProperties': false,
      },
      handler: (args) async {
        final query = (args['query'] as String).toLowerCase();
        final limit = args['limit'] as int? ?? 5;
        final rows = await syncService.listLocal('memory');
        final matches = rows
            .where(
              (row) =>
                  row['is_active'] != false &&
                  '${row['content'] ?? ''}'.toLowerCase().contains(query),
            )
            .take(limit)
            .toList();
        return {'memories': matches, 'count': matches.length};
      },
    );

    registerTool(
      name: 'search_conversations',
      description: 'Search locally cached conversation messages.',
      riskTier: 0,
      inputSchema: {
        'type': 'object',
        'properties': {
          'query': {'type': 'string', 'minLength': 1, 'maxLength': 500},
          'limit': {'type': 'integer', 'minimum': 1, 'maximum': 100},
        },
        'required': ['query'],
        'additionalProperties': false,
      },
      handler: (args) async {
        final query = (args['query'] as String).toLowerCase();
        final limit = args['limit'] as int? ?? 20;
        final rows = await syncService.listLocal('message');
        final matches = rows
            .where((row) => '${row['content'] ?? ''}'.toLowerCase().contains(query))
            .take(limit)
            .toList();
        return {'messages': matches, 'count': matches.length};
      },
    );
  }
}
