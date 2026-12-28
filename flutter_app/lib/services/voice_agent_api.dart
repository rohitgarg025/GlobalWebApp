import 'dart:convert';
import 'dart:typed_data';

import 'package:flutter/foundation.dart' show debugPrint;

import 'package:http/http.dart' as http;

import 'api_service.dart' show ApiService;
import 'auth_service.dart';
import 'speech_dictation.dart';

typedef Json = Map<String, dynamic>;

Json _map(Object? o) => o == null ? <String, dynamic>{} : Map<String, dynamic>.from(o as Map);
List<String> _strings(Object? o) => ((o as List?) ?? const []).map((e) => '$e').toList();

/// The API sends naive UTC timestamps.
DateTime? _time(Object? s) => s == null ? null : DateTime.parse('${s}Z').toLocal();

/// One row of the task table.
class VoiceTask {
  final String task;
  final String? details;
  final String assignee;
  final DateTime? deadline;
  final String? deadlineSaid;
  final String status; // not started | in progress | blocked | done | unknown
  final int? progressPct;
  final String? priority; // low | medium | high | critical
  final String? tradeoffs;
  final String? blockers;
  final String? dependencies;
  final String? saidAt; // "01:23" in the recording
  final List<String> needsReview;
  final String sourceQuote;

  // As a ticket draft:
  final List<String> questions; // 'assignee' / 'deadline' still to be answered before it can be a ticket
  final int? ticketId; // set once it's a ticket
  final int? assigneeUserId; // when the owner is an app user
  final bool skip; // left out of the tickets

  const VoiceTask({
    required this.task,
    this.details,
    required this.assignee,
    this.deadline,
    this.deadlineSaid,
    required this.status,
    this.progressPct,
    this.priority,
    this.tradeoffs,
    this.blockers,
    this.dependencies,
    this.saidAt,
    this.needsReview = const [],
    this.sourceQuote = '',
    this.questions = const [],
    this.ticketId,
    this.assigneeUserId,
    this.skip = false,
  });

  bool get isUnassigned => assignee == 'Unassigned';
  bool get isTicket => ticketId != null;
  bool get needsOwner => questions.contains('assignee');
  bool get needsDeadline => questions.contains('deadline');

  factory VoiceTask.fromJson(Json j) => VoiceTask(
        task: j['task'] as String? ?? '',
        details: j['details'] as String?,
        assignee: j['assignee'] as String? ?? 'Unassigned',
        deadline: j['deadline'] == null ? null : DateTime.tryParse(j['deadline'] as String),
        deadlineSaid: j['deadline_said'] as String?,
        status: j['status'] as String? ?? 'unknown',
        progressPct: (j['progress_pct'] as num?)?.toInt(),
        priority: j['priority'] as String?,
        tradeoffs: j['tradeoffs'] as String?,
        blockers: j['blockers'] as String?,
        dependencies: j['dependencies'] as String?,
        saidAt: j['said_at'] as String?,
        needsReview: _strings(j['needs_review']),
        sourceQuote: j['source_quote'] as String? ?? '',
        questions: _strings(j['questions']),
        ticketId: (j['ticket_id'] as num?)?.toInt(),
        assigneeUserId: (j['assignee_user_id'] as num?)?.toInt(),
        skip: j['skip'] == true,
      );
}

/// Someone to assign tickets to (anyone else can be typed by name).
class TeamMember {
  final int id;
  final String name;
  final String? email;
  final List<int> boards; // which of my boards they're on
  const TeamMember(this.id, this.name, {this.email, this.boards = const []});

  factory TeamMember.fromJson(Json j) => TeamMember(
        j['id'] as int,
        j['name'] as String? ?? '',
        email: j['email'] as String?,
        boards: ((j['boards'] as List?) ?? const []).map((e) => (e as num).toInt()).toList(),
      );
}

/// A board: a team (Sales, Site A) or a project. Its manager decides who is on it.
class Board {
  final int id;
  final String name;
  final String kind; // team | project
  final String? description;
  final String visibility; // hidden | listed
  final int? projectId;
  final String? projectName;
  final String? myRole; // manager | member | null (not on it)
  final bool isMember;
  final bool requested; // I've asked to join
  final int memberCount;
  final List<String> managers;
  final List<String> memberNames;
  final int open;
  final int overdue;
  final int done;
  final int pendingRequests;
  final List<BoardPerson> members; // only when opened, for members
  final List<AccessRequest> requests; // only for managers

  const Board({
    required this.id,
    required this.name,
    this.kind = 'team',
    this.description,
    this.visibility = 'hidden',
    this.projectId,
    this.projectName,
    this.myRole,
    this.isMember = false,
    this.requested = false,
    this.memberCount = 0,
    this.managers = const [],
    this.memberNames = const [],
    this.open = 0,
    this.overdue = 0,
    this.done = 0,
    this.pendingRequests = 0,
    this.members = const [],
    this.requests = const [],
  });

  bool get isManager => myRole == 'manager';
  bool get isListed => visibility == 'listed';
  bool get isProject => kind == 'project';

  factory Board.fromJson(Json j) {
    final c = j['counts'] == null ? const <String, dynamic>{} : _map(j['counts']);
    return Board(
      id: j['id'] as int,
      name: j['name'] as String? ?? '',
      kind: j['kind'] as String? ?? 'team',
      description: j['description'] as String?,
      visibility: j['visibility'] as String? ?? 'hidden',
      projectId: (j['project_id'] as num?)?.toInt(),
      projectName: j['project_name'] as String?,
      myRole: j['my_role'] as String?,
      isMember: j['is_member'] == true,
      requested: j['requested'] == true,
      memberCount: (j['member_count'] as num?)?.toInt() ?? 0,
      managers: ((j['managers'] as List?) ?? const []).map((e) => '$e').toList(),
      memberNames: ((j['member_names'] as List?) ?? const []).map((e) => '$e').toList(),
      open: (c['open'] as num?)?.toInt() ?? 0,
      overdue: (c['overdue'] as num?)?.toInt() ?? 0,
      done: (c['done'] as num?)?.toInt() ?? 0,
      pendingRequests: (j['pending_requests'] as num?)?.toInt() ?? 0,
      members: ((j['members'] as List?) ?? const []).map((e) => BoardPerson.fromJson(_map(e))).toList(),
      requests: ((j['requests'] as List?) ?? const []).map((e) => AccessRequest.fromJson(_map(e))).toList(),
    );
  }
}

class BoardPerson {
  final int userId;
  final String name;
  final String? email;
  final String role; // manager | member
  const BoardPerson(this.userId, this.name, this.email, this.role);

  factory BoardPerson.fromJson(Json j) =>
      BoardPerson(j['user_id'] as int, j['name'] as String? ?? '', j['email'] as String?, j['role'] as String? ?? 'member');
}

class AccessRequest {
  final int id;
  final int userId;
  final String name;
  final String? email;
  final String? note;
  final DateTime? createdAt;
  const AccessRequest(this.id, this.userId, this.name, this.email, this.note, this.createdAt);

  factory AccessRequest.fromJson(Json j) => AccessRequest(j['id'] as int, j['user_id'] as int, j['name'] as String? ?? '',
      j['email'] as String?, j['note'] as String?, _time(j['created_at']));
}

class CompanyProject {
  final int id;
  final String name;
  const CompanyProject(this.id, this.name);
}

/// One entry in a ticket's history.
class TicketEntry {
  final int id;
  final String? author;
  final String? text; // what was said or typed
  final String? summary; // the update in clear English, or a system note
  final String via; // voice | text | system
  final List<Map<String, dynamic>> changes; // [{field, from, to}]
  final DateTime? createdAt;

  const TicketEntry({
    required this.id,
    this.author,
    this.text,
    this.summary,
    this.via = 'text',
    this.changes = const [],
    this.createdAt,
  });

  factory TicketEntry.fromJson(Json j) => TicketEntry(
        id: j['id'] as int,
        author: j['author'] as String?,
        text: j['text'] as String?,
        summary: j['summary'] as String?,
        via: j['via'] as String? ?? 'text',
        changes: ((j['changes'] as List?) ?? const []).map((e) => _map(e)).toList(),
        createdAt: _time(j['created_at']),
      );
}

/// A ticket in the shared list.
class Ticket {
  final int id;
  final String key; // "T-12"
  final String title;
  final String? details;
  final String? assignee;
  final int? assigneeUserId;
  final DateTime? deadline;
  final String? deadlineSaid;
  final String status; // todo | in_progress | in_review | done (the board's columns)
  final String? priority;
  final int? progressPct;
  final String? blockers; // set = flagged as blocked
  final String? reporter;
  final int? reporterUserId;
  final String? sourceQuote;
  final bool overdue;
  final DateTime? createdAt;
  final DateTime? updatedAt;
  final int? parentId; // set on a subtask
  final String? parentKey;
  final int subtasksDone;
  final int subtasksTotal;
  // only when the ticket is opened:
  final List<TicketEntry> updates;
  final List<Ticket> subtasks;
  final List<TicketLinkItem> links;
  final Ticket? parent;
  final int? boardId; // null = a direct task
  final String? boardName;
  final bool canDelete;
  final bool canMove; // may put it on a board or take it off (sent with one ticket only)
  final int attachmentsCount; // files attached, for the paperclip on cards
  final List<TicketFile> attachments; // only when the ticket is opened

  const Ticket({
    required this.id,
    required this.key,
    required this.title,
    this.details,
    this.assignee,
    this.assigneeUserId,
    this.deadline,
    this.deadlineSaid,
    required this.status,
    this.priority,
    this.progressPct,
    this.blockers,
    this.reporter,
    this.reporterUserId,
    this.sourceQuote,
    this.overdue = false,
    this.createdAt,
    this.updatedAt,
    this.parentId,
    this.parentKey,
    this.subtasksDone = 0,
    this.subtasksTotal = 0,
    this.updates = const [],
    this.subtasks = const [],
    this.links = const [],
    this.parent,
    this.boardId,
    this.boardName,
    this.canDelete = false,
    this.canMove = false,
    this.attachmentsCount = 0,
    this.attachments = const [],
  });

  bool get isDone => status == 'done';
  bool get isBlocked => blockers != null && !isDone;
  bool get isSubtask => parentId != null;

  factory Ticket.fromJson(Json j) => Ticket(
        id: j['id'] as int,
        key: j['key'] as String? ?? 'T-${j['id']}',
        title: j['title'] as String? ?? '',
        details: j['details'] as String?,
        assignee: j['assignee'] as String?,
        assigneeUserId: (j['assignee_user_id'] as num?)?.toInt(),
        deadline: j['deadline'] == null ? null : DateTime.tryParse(j['deadline'] as String),
        deadlineSaid: j['deadline_said'] as String?,
        status: j['status'] as String? ?? 'todo',
        priority: j['priority'] as String?,
        progressPct: (j['progress_pct'] as num?)?.toInt(),
        blockers: j['blockers'] as String?,
        reporter: j['reporter'] as String?,
        reporterUserId: (j['reporter_user_id'] as num?)?.toInt(),
        sourceQuote: j['source_quote'] as String?,
        overdue: j['overdue'] == true,
        createdAt: _time(j['created_at']),
        updatedAt: _time(j['updated_at']),
        parentId: (j['parent_id'] as num?)?.toInt(),
        parentKey: j['parent_key'] as String?,
        subtasksDone: (j['subtasks_done'] as num?)?.toInt() ?? 0,
        subtasksTotal: (j['subtasks_total'] as num?)?.toInt() ?? 0,
        updates: ((j['updates'] as List?) ?? const []).map((e) => TicketEntry.fromJson(_map(e))).toList(),
        subtasks: ((j['subtasks'] as List?) ?? const []).map((e) => Ticket.fromJson(_map(e))).toList(),
        links: ((j['links'] as List?) ?? const []).map((e) => TicketLinkItem.fromJson(_map(e))).toList(),
        parent: j['parent'] == null ? null : Ticket.fromJson(_map(j['parent'])),
        boardId: (j['board_id'] as num?)?.toInt(),
        boardName: j['board_name'] as String?,
        canDelete: j['can_delete'] == true,
        canMove: j['can_move'] == true,
        attachmentsCount: (j['attachments_count'] as num?)?.toInt() ?? 0,
        attachments: ((j['attachments'] as List?) ?? const []).map((e) => TicketFile.fromJson(_map(e))).toList(),
      );
}

/// Something that happened to me in Task Management: added to a board, a task assigned to me,
/// my request to join answered, an update on one of my tasks.
class TaskNotice {
  final int id;
  final String kind; // board_added | board_role | board_removed | board_request | request_answered | task_assigned | task_updated
  final String title;
  final String? body;
  final int? boardId;
  final int? ticketId;
  final String? actor;
  final DateTime? createdAt;
  final bool read;
  const TaskNotice({
    required this.id,
    required this.kind,
    required this.title,
    this.body,
    this.boardId,
    this.ticketId,
    this.actor,
    this.createdAt,
    this.read = false,
  });

  factory TaskNotice.fromJson(Json j) => TaskNotice(
        id: j['id'] as int,
        kind: j['kind'] as String? ?? '',
        title: j['title'] as String? ?? '',
        body: j['body'] as String?,
        boardId: (j['board_id'] as num?)?.toInt(),
        ticketId: (j['ticket_id'] as num?)?.toInt(),
        actor: j['actor'] as String?,
        createdAt: _time(j['created_at']),
        read: j['read'] == true,
      );
}

/// Files that can be attached to a ticket: Excel, Word, PDF and photos.
const kAttachmentExtensions = ['pdf', 'doc', 'docx', 'xls', 'xlsx', 'csv', 'jpg', 'jpeg', 'png'];
const kMaxAttachmentMb = 20;

/// A file attached to a ticket.
class TicketFile {
  final int id;
  final String name;
  final int size;
  final String? contentType;
  final String? uploadedBy;
  final DateTime? createdAt;
  final bool canRemove;
  const TicketFile({
    required this.id,
    required this.name,
    required this.size,
    this.contentType,
    this.uploadedBy,
    this.createdAt,
    this.canRemove = false,
  });

  String get ext => name.contains('.') ? name.split('.').last.toLowerCase() : '';
  bool get isImage => const ['jpg', 'jpeg', 'png'].contains(ext);
  bool get isPdf => ext == 'pdf';

  factory TicketFile.fromJson(Json j) => TicketFile(
        id: j['id'] as int,
        name: j['name'] as String? ?? 'file',
        size: (j['size'] as num?)?.toInt() ?? 0,
        contentType: j['content_type'] as String?,
        uploadedBy: j['uploaded_by'] as String?,
        createdAt: _time(j['created_at']),
        canRemove: j['can_remove'] == true,
      );
}

/// A linked work item, seen from the ticket it's listed on: "blocks T-5", "relates to T-2".
class TicketLinkItem {
  final int id;
  final String kind; // blocks | is blocked by | relates to | duplicates | is duplicated by
  final Ticket ticket;
  const TicketLinkItem(this.id, this.kind, this.ticket);

  factory TicketLinkItem.fromJson(Json j) =>
      TicketLinkItem(j['id'] as int, j['kind'] as String? ?? 'relates to', Ticket.fromJson(_map(j['ticket'])));
}

const kLinkKinds = ['blocks', 'is blocked by', 'relates to', 'duplicates', 'is duplicated by'];

/// What was read from one update.
class VoiceResult {
  final String title;
  final List<VoiceTask> tasks;
  final List<String> decisions;
  final List<String> openQuestions;
  final String extractor; // claude | chrome-ai | webllm (on-device AI) | rules (basic mode)
  final String? notice; // e.g. Claude was unavailable, so a simpler reader was used

  const VoiceResult({
    required this.title,
    required this.tasks,
    required this.decisions,
    required this.openQuestions,
    this.extractor = 'rules',
    this.notice,
  });

  bool get readByAI => extractor != 'rules';

  String get readerLabel => switch (extractor) {
        'claude' => 'Read by Claude',
        'rules' => 'Read in basic mode: task titles are taken from your words.',
        _ => 'Read by on-device AI',
      };

  int get reviewCount => tasks.where((t) => t.needsReview.isNotEmpty).length;

  factory VoiceResult.fromJson(Json j) => VoiceResult(
        title: j['title'] as String? ?? '',
        tasks: ((j['tasks'] as List?) ?? const []).map((e) => VoiceTask.fromJson(_map(e))).toList(),
        decisions: _strings(j['decisions']),
        openQuestions: _strings(j['open_questions']),
        extractor: j['extractor'] as String? ?? 'rules',
        notice: j['notice'] as String?,
      );
}

/// One spoken or typed update and its answer.
class VoiceTurn {
  final int id;
  final int conversationId;
  final String inputType; // voice | text
  final String status; // extracting | done | failed
  final String? transcript;
  final double? durationS;
  final VoiceResult? result;
  final String? error;
  final DateTime? createdAt;

  const VoiceTurn({
    required this.id,
    required this.conversationId,
    required this.inputType,
    required this.status,
    this.transcript,
    this.durationS,
    this.result,
    this.error,
    this.createdAt,
  });

  bool get isBusy => status == 'extracting';
  bool get isDone => status == 'done';
  bool get isFailed => status == 'failed';
  bool get isVoice => inputType == 'voice';

  factory VoiceTurn.fromJson(Json j) => VoiceTurn(
        id: j['id'] as int,
        conversationId: j['conversation_id'] as int,
        inputType: j['input_type'] as String? ?? 'text',
        status: j['status'] as String? ?? 'extracting',
        transcript: j['transcript'] as String?,
        durationS: (j['duration_s'] as num?)?.toDouble(),
        result: j['result'] == null ? null : VoiceResult.fromJson(_map(j['result'])),
        error: j['error'] as String?,
        createdAt: _time(j['created_at']),
      );
}

/// A chat in the history sidebar.
class VoiceConversation {
  final int id;
  final String title;
  final DateTime? updatedAt;
  final int turnCount;
  final List<VoiceTurn> turns;

  const VoiceConversation({
    required this.id,
    required this.title,
    this.updatedAt,
    this.turnCount = 0,
    this.turns = const [],
  });

  factory VoiceConversation.fromJson(Json j) => VoiceConversation(
        id: j['id'] as int,
        title: j['title'] as String? ?? 'New chat',
        updatedAt: _time(j['updated_at']),
        turnCount: (j['turn_count'] as num?)?.toInt() ?? 0,
        turns: ((j['turns'] as List?) ?? const []).map((e) => VoiceTurn.fromJson(_map(e))).toList(),
      );
}

/// What people see when something technical goes wrong (server down, network, a crash, an
/// unexpected answer). The details go to the debug console, not the screen.
const kTaskManagementDown = 'Task Management isn\'t working right now. Please try again in a moment.';

/// An error worth showing as it is: a short message meant for the user, such as
/// "Give the board a name" or "Only managers can create boards".
class TaskError implements Exception {
  final String message;
  const TaskError(this.message);

  @override
  String toString() => message;
}

/// The words to show for any error from this module: a [TaskError]'s own message, else the
/// standard one.
String friendlyError(Object e) => e is TaskError ? e.message : kTaskManagementDown;

/// Task Management API (`/api/voice-agent`): boards, tickets, and turning a spoken or typed update
/// into tickets.
class VoiceAgentApi {
  static String get _base => '${ApiService.baseUrl}/api/voice-agent';
  static Map<String, String> get _auth => AuthService.authHeaders;

  /// Turns a failed response into an error fit to show. Short messages the server wrote for
  /// people (409 "Give the board a name", 403 "Only managers…", 404 "That board doesn't exist.")
  /// are kept (FastAPI's own validation errors are lists, so they don't count); anything
  /// technical (500s, gateway errors, odd answers) becomes [kTaskManagementDown].
  static Never _fail(http.Response res, String fallback) {
    if (res.statusCode == 401) {
      AuthService.handleUnauthorized();
      throw const TaskError('Your session has ended. Please sign in again.');
    }
    String? detail;
    try {
      final err = jsonDecode(res.body);
      if (err is Map && err['detail'] is String) detail = (err['detail'] as String).trim();
    } catch (_) {}
    final forPeople = detail != null &&
        detail.isNotEmpty &&
        detail.length <= 200 &&
        const {400, 403, 404, 409, 422}.contains(res.statusCode) &&
        !detail.contains('Traceback') &&
        !detail.contains('Error:');
    if (forPeople) throw TaskError(detail);
    debugPrint('Task Management: $fallback failed (${res.statusCode}): ${res.body}');
    throw const TaskError(kTaskManagementDown);
  }

  /// Runs a network call; a timeout, a dropped connection or an answer that can't be read
  /// becomes [kTaskManagementDown] (the details go to the debug console).
  static Future<T> _guard<T>(Future<T> Function() call) async {
    try {
      return await call();
    } on TaskError {
      rethrow;
    } catch (e) {
      debugPrint('Task Management: request failed: $e');
      throw const TaskError(kTaskManagementDown);
    }
  }

  static Future<dynamic> _send(String method, String path, {Object? body, String fail = 'Request failed'}) =>
      _guard(() => _sendRaw(method, path, body: body, fail: fail));

  static Future<dynamic> _sendRaw(String method, String path, {Object? body, required String fail}) async {
    final req = http.Request(method, Uri.parse('$_base$path'))..headers.addAll(_auth);
    if (body != null) {
      req.headers['Content-Type'] = 'application/json';
      req.body = jsonEncode(body);
    }
    final res = await http.Response.fromStream(await req.send().timeout(const Duration(seconds: 30)));
    if (res.statusCode < 200 || res.statusCode >= 300) _fail(res, fail);
    return res.body.isEmpty ? null : jsonDecode(res.body);
  }

  static Future<List<VoiceConversation>> conversations() async =>
      ((await _send('GET', '/conversations', fail: 'Could not load your chats')) as List)
          .map((e) => VoiceConversation.fromJson(_map(e)))
          .toList();

  static Future<VoiceConversation> conversation(int id) async =>
      VoiceConversation.fromJson(_map(await _send('GET', '/conversations/$id', fail: 'Could not open this chat')));

  static Future<void> rename(int id, String title) =>
      _send('PATCH', '/conversations/$id', body: {'title': title}, fail: 'Could not rename');

  static Future<void> delete(int id) => _send('DELETE', '/conversations/$id', fail: 'Could not delete');

  /// Sends a typed update ([text]) or a [dictation]. Leave [conversationId] null to start a new
  /// chat. Returns the chat and the new turn (still being read: poll [turn]).
  static Future<(VoiceConversation, VoiceTurn)> send({
    int? conversationId,
    String? text,
    Dictation? dictation,
    Map<String, dynamic>? extraction, // from on-device AI (VoiceAI.extract)
  }) =>
      _guard(() async {
    final req = http.MultipartRequest('POST', Uri.parse('$_base/turns'))..headers.addAll(_auth);
    if (conversationId != null) req.fields['conversation_id'] = '$conversationId';
    if (dictation != null) {
      req.fields['text'] = dictation.text;
      req.fields['spoken'] = 'true';
      req.fields['duration_s'] = (dictation.duration.inMilliseconds / 1000).toStringAsFixed(1);
      req.fields['segments'] = jsonEncode([for (final s in dictation.segments) s.toJson()]);
    } else {
      req.fields['text'] = text ?? '';
    }
    if (extraction != null) req.fields['extraction'] = jsonEncode(extraction);
    final res = await http.Response.fromStream(await req.send().timeout(const Duration(minutes: 1)));
    if (res.statusCode != 201) _fail(res, 'Could not send your update');
    final body = _map(jsonDecode(res.body));
    return (VoiceConversation.fromJson(_map(body['conversation'])), VoiceTurn.fromJson(_map(body['turn'])));
  });

  /// Who reads the tasks on the server: 'claude', or 'rules' (then the on-device model is used
  /// where the browser can run it).
  /// Whether this user may create boards (managers and above).
  static Future<bool> canCreateBoards() async =>
      _map(await _send('GET', '/settings', fail: 'Could not load settings'))['can_create_boards'] == true;

  static Future<String> reader() async =>
      _map(await _send('GET', '/settings', fail: 'Could not load settings'))['reader'] as String? ?? 'rules';

  /// First names of the app's users, given to the on-device model so it recognises them.
  static Future<List<String>> people() async =>
      ((await _send('GET', '/people', fail: 'Could not load people')) as List).map((e) => '$e').toList();

  static Future<VoiceTurn> turn(int id) async => VoiceTurn.fromJson(_map(await _send('GET', '/turns/$id')));

  static Future<VoiceTurn> retry(int id) async =>
      VoiceTurn.fromJson(_map(await _send('POST', '/turns/$id/retry', fail: 'Could not retry')));

  // ── Ticket drafts in a turn ───────────────────────────────────────────────

  /// App users to pick from when assigning.
  static Future<List<TeamMember>> team() async =>
      ((await _send('GET', '/team', fail: 'Could not load the team')) as List)
          .map((e) => TeamMember.fromJson(_map(e)))
          .toList();

  /// The answer to "who should do this / by when?", e.g. "Rahul, by Friday".
  static Future<VoiceTurn> answer(int turnId, String text, {bool spoken = false}) async =>
      VoiceTurn.fromJson(_map(await _send('POST', '/turns/$turnId/answer',
          body: {'text': text, 'spoken': spoken}, fail: 'Could not use that answer')));

  /// A tap on a draft: {assignee, deadline (YYYY-MM-DD or null), title, details, priority, skip}.
  static Future<VoiceTurn> editDraft(int turnId, int index, Map<String, dynamic> changes) async =>
      VoiceTurn.fromJson(_map(await _send('PATCH', '/turns/$turnId/tasks/$index', body: changes, fail: 'Could not change that')));

  /// Makes the turn's drafts into tickets on [boardId], or as direct tasks when it's null.
  static Future<(VoiceTurn, List<Ticket>)> createTickets(int turnId, {int? boardId}) async {
    final body = _map(await _send('POST', '/turns/$turnId/tickets',
        body: {'board_id': boardId}, fail: 'Could not create the tickets'));
    return (
      VoiceTurn.fromJson(_map(body['turn'])),
      ((body['tickets'] as List?) ?? const []).map((e) => Ticket.fromJson(_map(e))).toList(),
    );
  }

  // ── Tickets ───────────────────────────────────────────────────────────────

  /// The board. view: all | mine | open | overdue | blocked | done | reported. Subtasks are left
  /// out (they show on their parent) unless searching. Returns the tickets and the count per view.
  /// [scope]: board (with [boardId]) | mine (assigned to me anywhere) | reported (assigned by me)
  /// | all (everything I may see).
  static Future<(List<Ticket>, Map<String, int>)> tickets(
      {String view = 'all', String? q, String? scope, int? boardId}) async {
    final query = 'view=$view'
        '${scope == null ? '' : '&scope=$scope'}'
        '${boardId == null ? '' : '&board_id=$boardId'}'
        '${q == null || q.trim().isEmpty ? '' : '&q=${Uri.encodeQueryComponent(q.trim())}'}';
    final body = _map(await _send('GET', '/tickets?$query', fail: 'Could not load tickets'));
    final counts = _map(body['counts']).map((k, v) => MapEntry(k, (v as num).toInt()));
    return (((body['tickets'] as List?) ?? const []).map((e) => Ticket.fromJson(_map(e))).toList(), counts);
  }

  static Future<Ticket> ticket(int id) async =>
      Ticket.fromJson(_map(await _send('GET', '/tickets/$id', fail: 'Could not open the ticket')));

  /// {title, details, assignee, deadline (YYYY-MM-DD or null), status, priority, progress_pct, blockers}
  static Future<Ticket> editTicket(int id, Map<String, dynamic> changes) async =>
      Ticket.fromJson(_map(await _send('PATCH', '/tickets/$id', body: changes, fail: 'Could not change the ticket')));

  /// A spoken or typed update; its status, progress, blocker or new deadline is applied to the ticket.
  static Future<Ticket> postUpdate(int id, String text, {bool spoken = false}) async =>
      Ticket.fromJson(_map(await _send('POST', '/tickets/$id/updates',
          body: {'text': text, 'spoken': spoken}, fail: 'Could not post the update')));

  /// Attaches files (name, bytes) to a ticket; returns the ticket with its files.
  static Future<Ticket> attachFiles(int ticketId, List<(String, Uint8List)> files) => _guard(() async {
        final req = http.MultipartRequest('POST', Uri.parse('$_base/tickets/$ticketId/attachments'))
          ..headers.addAll(_auth);
        for (final (name, bytes) in files) {
          req.files.add(http.MultipartFile.fromBytes('files', bytes, filename: name));
        }
        final res = await http.Response.fromStream(await req.send().timeout(const Duration(minutes: 3)));
        if (res.statusCode != 201) _fail(res, 'Could not attach the files');
        return Ticket.fromJson(_map(jsonDecode(res.body)));
      });

  /// An attached file's bytes, to download or open in a new tab.
  static Future<Uint8List> fileBytes(int ticketId, int fileId) => _guard(() async {
        final res = await http
            .get(Uri.parse('$_base/tickets/$ticketId/attachments/$fileId'), headers: _auth)
            .timeout(const Duration(minutes: 2));
        if (res.statusCode != 200) _fail(res, 'Could not open the file');
        return res.bodyBytes;
      });

  static Future<Ticket> removeFile(int ticketId, int fileId) async =>
      Ticket.fromJson(_map(await _send('DELETE', '/tickets/$ticketId/attachments/$fileId', fail: 'Could not remove the file')));

  /// My latest notifications (newest first) and how many are unread.
  static Future<(List<TaskNotice>, int)> notifications({int limit = 30}) async {
    final j = _map(await _send('GET', '/notifications?limit=$limit', fail: 'Could not load updates'));
    return (
      ((j['items'] as List?) ?? const []).map((e) => TaskNotice.fromJson(_map(e))).toList(),
      (j['unread'] as num?)?.toInt() ?? 0,
    );
  }

  /// How many notifications I haven't read.
  static Future<int> unreadNotifications() async =>
      ((_map(await _send('GET', '/notifications/unread', fail: 'Could not load updates'))['unread'] as num?) ?? 0)
          .toInt();

  /// Marks [ids] read, or all of mine when null. Returns how many are still unread.
  static Future<int> readNotifications([List<int>? ids]) async =>
      ((_map(await _send('POST', '/notifications/read', body: {'ids': ids}, fail: 'Could not update'))['unread']
                  as num?) ??
              0)
          .toInt();

  static Future<void> deleteTicket(int id) => _send('DELETE', '/tickets/$id', fail: 'Could not delete the ticket');

  /// A ticket made by hand: {title, details, assignee, deadline, priority, status, parent_id}.
  /// With parent_id it's a subtask. Returns the new ticket.
  static Future<Ticket> createTicket(Map<String, dynamic> fields) async =>
      Ticket.fromJson(_map(await _send('POST', '/tickets', body: fields, fail: 'Could not create the ticket')));

  /// Links [ref] ("T-5") to ticket [id] as [kind] (one of kLinkKinds). Returns ticket [id].
  static Future<Ticket> addLink(int id, String ref, String kind) async =>
      Ticket.fromJson(_map(await _send('POST', '/tickets/$id/links',
          body: {'ticket': ref, 'kind': kind}, fail: 'Could not link that')));

  static Future<Ticket> removeLink(int id, int linkId) async =>
      Ticket.fromJson(_map(await _send('DELETE', '/tickets/$id/links/$linkId', fail: 'Could not remove the link')));

  // ── Boards ──

  static Future<List<Board>> boards() async =>
      ((await _send('GET', '/boards', fail: 'Could not load boards')) as List).map((e) => Board.fromJson(_map(e))).toList();

  static Future<Board> board(int id) async => Board.fromJson(_map(await _send('GET', '/boards/$id', fail: 'Could not open the board')));

  /// {name, kind, description, visibility, project_id, member_ids}
  static Future<Board> createBoard(Map<String, dynamic> fields) async =>
      Board.fromJson(_map(await _send('POST', '/boards', body: fields, fail: 'Could not create the board')));

  static Future<Board> updateBoard(int id, Map<String, dynamic> changes) async =>
      Board.fromJson(_map(await _send('PATCH', '/boards/$id', body: changes, fail: 'Could not change the board')));

  static Future<void> deleteBoard(int id) => _send('DELETE', '/boards/$id', fail: 'Could not delete the board');

  static Future<Board> addMember(int boardId, int userId, {String role = 'member'}) async => Board.fromJson(
      _map(await _send('POST', '/boards/$boardId/members', body: {'user_id': userId, 'role': role}, fail: 'Could not add them')));

  static Future<Board> setRole(int boardId, int userId, String role) async => Board.fromJson(
      _map(await _send('PATCH', '/boards/$boardId/members/$userId', body: {'role': role}, fail: 'Could not change their role')));

  /// Removes someone (managers), or leaves the board (your own id).
  static Future<void> removeMember(int boardId, int userId) =>
      _send('DELETE', '/boards/$boardId/members/$userId', fail: 'Could not remove them');

  static Future<Board> requestAccess(int boardId, {String? note}) async => Board.fromJson(
      _map(await _send('POST', '/boards/$boardId/requests', body: {'note': note}, fail: 'Could not send the request')));

  static Future<Board> decideRequest(int boardId, int requestId, bool approve) async => Board.fromJson(_map(
      await _send('POST', '/boards/$boardId/requests/$requestId', body: {'approve': approve}, fail: 'Could not answer')));

  static Future<List<CompanyProject>> projects() async =>
      ((await _send('GET', '/projects', fail: 'Could not load projects')) as List)
          .map((e) => CompanyProject(_map(e)['id'] as int, _map(e)['name'] as String? ?? ''))
          .toList();

  /// Every ticket as one Excel file: (bytes, file name).
  static Future<(Uint8List, String)> exportTickets({String scope = 'all', int? boardId}) => _guard(() async {
    final res = await http
        .get(Uri.parse('$_base/tickets/export?scope=$scope${boardId == null ? '' : '&board_id=$boardId'}'), headers: _auth)
        .timeout(const Duration(minutes: 1));
    if (res.statusCode != 200) _fail(res, 'Download failed');
    final cd = res.headers['content-disposition'] ?? '';
    return (res.bodyBytes, RegExp(r'filename="([^"]+)"').firstMatch(cd)?.group(1) ?? 'tickets.xlsx');
  });

  /// The task table as 'xlsx' or 'csv': (bytes, file name).
  static Future<(Uint8List, String)> download(int turnId, String format) => _guard(() async {
    final res = await http
        .get(Uri.parse('$_base/turns/$turnId/download?format=$format'), headers: _auth)
        .timeout(const Duration(minutes: 1));
    if (res.statusCode != 200) _fail(res, 'Download failed');
    final cd = res.headers['content-disposition'] ?? '';
    final name = RegExp(r'filename="([^"]+)"').firstMatch(cd)?.group(1) ?? 'Tasks.$format';
    return (res.bodyBytes, name);
  });
}
