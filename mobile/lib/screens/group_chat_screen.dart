import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:image_picker/image_picker.dart';
import 'package:share_plus/share_plus.dart';
import 'package:url_launcher/url_launcher.dart';
import '../core/api_client.dart';
import '../core/theme.dart';
import '../core/utils.dart';
import '../core/ws_client.dart';
import '../providers/app_providers.dart';
import '../widgets/common.dart';

class GroupChatScreen extends ConsumerStatefulWidget {
  final String code;
  const GroupChatScreen({super.key, required this.code});

  @override
  ConsumerState<GroupChatScreen> createState() => _GroupChatScreenState();
}

class _GroupChatScreenState extends ConsumerState<GroupChatScreen> {
  final _scrollCtrl = ScrollController();
  GroupWebSocketClient? _ws;

  bool _loading = true;
  bool _loadingMore = false;
  bool _wsConnected = true;
  String? _error;

  Map<String, dynamic> _group = {};
  bool _isAdmin = false;
  int _memberCount = 1;
  List<Map<String, dynamic>> _polls = [];
  bool _hasMore = false;
  int? _nextBeforeId;
  Map<String, dynamic> _pendingDues = {'total_i_owe': '0.00', 'unpaid_poll_count': 0, 'unpaid_polls': []};

  final Set<int> _expandedPolls = {};
  final Set<int> _expandedOrders = {};
  bool _spinnerOpen = false;

  @override
  void initState() {
    super.initState();
    _scrollCtrl.addListener(_onScroll);
    _loadInitial();
    _ws = GroupWebSocketClient(
      groupCode: widget.code,
      getToken: () => ref.read(tokenStorageProvider).getAccessToken(),
      onStatus: (ok) {
        if (mounted) setState(() => _wsConnected = ok);
      },
      onMessage: _handleWsMessage,
    )..connect();
  }

  @override
  void dispose() {
    _ws?.dispose();
    _scrollCtrl.dispose();
    super.dispose();
  }

  void _onScroll() {
    if (_scrollCtrl.hasClients && _scrollCtrl.position.pixels < 100 && _hasMore && !_loadingMore) {
      _loadMore();
    }
  }

  Future<void> _handleWsMessage(Map<String, dynamic> msg) async {
    if (!mounted) return;
    if (msg['type'] == 'payer_picked') {
      final sp = msg['spinner'] ?? (msg['pick'] is Map ? msg['pick']['spinner'] : null);
      if (sp is Map && !_spinnerOpen) {
        _spinnerOpen = true;
        await showSpinnerWheelDialog(context, Map<String, dynamic>.from(sp));
        _spinnerOpen = false;
      }
      await _refreshLatest(scrollDown: true);
    } else if (msg['event'] == 'poll.deleted' && msg['poll_id'] != null) {
      final delId = msg['poll_id'] as int;
      setState(() => _polls.removeWhere((p) => p['id'] == delId));
      await _refreshLatest();
    } else {
      await _refreshLatest();
    }
  }

  Future<void> _loadInitial() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final api = ref.read(apiClientProvider);
      final results = await Future.wait<dynamic>([
        api.get('/api/v1/groups/${widget.code}/today/'),
        api.get('/api/v1/groups/${widget.code}/timeline/', queryParameters: {'limit': 10}),
      ]);
      final today = Map<String, dynamic>.from(results[0] as Map);
      final tl = Map<String, dynamic>.from(results[1] as Map);

      _group = Map<String, dynamic>.from(today['group'] as Map? ?? {});
      _isAdmin = today['is_admin'] == true || today['is_owner'] == true;
      _memberCount = (today['active_members'] as List? ?? []).length;

      _polls = (tl['polls'] as List? ?? []).map((e) => Map<String, dynamic>.from(e as Map)).toList();
      _hasMore = tl['has_more'] == true;
      _nextBeforeId = tl['next_before_id'] as int?;
      if (tl['pending_dues'] is Map) {
        _pendingDues = Map<String, dynamic>.from(tl['pending_dues'] as Map);
      }

      _expandedPolls.clear();
      if (_polls.isNotEmpty) {
        _expandedPolls.add(_polls.last['id'] as int);
      }
      setState(() => _loading = false);
      WidgetsBinding.instance.addPostFrameCallback((_) => _scrollToBottom());
    } on ApiException catch (e) {
      setState(() {
        _error = e.detail;
        _loading = false;
      });
    }
  }

  Future<void> _refreshLatest({bool scrollDown = false}) async {
    try {
      final tl = await ref.read(apiClientProvider).get(
        '/api/v1/groups/${widget.code}/timeline/',
        queryParameters: {'limit': 10},
      );
      if (tl is! Map || !mounted) return;
      final incoming = (tl['polls'] as List? ?? [])
          .map((e) => Map<String, dynamic>.from(e as Map))
          .toList();
      final incomingById = {for (final p in incoming) p['id'] as int: p};
      final existingIds = _polls.map((p) => p['id'] as int).toSet();

      final updated = _polls.map((p) => incomingById[p['id'] as int] ?? p).toList();
      final brandNew = incoming.where((p) => !existingIds.contains(p['id'] as int)).toList();
      for (final bp in brandNew) {
        _expandedPolls.add(bp['id'] as int);
      }
      updated.addAll(brandNew);
      updated.sort((a, b) => (a['id'] as int).compareTo(b['id'] as int));

      setState(() {
        _polls = updated;
        if (tl['pending_dues'] is Map) {
          _pendingDues = Map<String, dynamic>.from(tl['pending_dues'] as Map);
        }
      });
      if (scrollDown && brandNew.isNotEmpty) {
        WidgetsBinding.instance.addPostFrameCallback((_) => _scrollToBottom());
      }
    } catch (_) {}
  }

  Future<void> _loadMore() async {
    if (!_hasMore || _nextBeforeId == null || _loadingMore) return;
    setState(() => _loadingMore = true);
    try {
      final prevExtent = _scrollCtrl.hasClients ? _scrollCtrl.position.maxScrollExtent : 0.0;
      final prevOffset = _scrollCtrl.hasClients ? _scrollCtrl.position.pixels : 0.0;

      final tl = await ref.read(apiClientProvider).get(
        '/api/v1/groups/${widget.code}/timeline/',
        queryParameters: {'before_id': _nextBeforeId, 'limit': 10},
      );
      if (tl is Map && mounted) {
        final older = (tl['polls'] as List? ?? [])
            .map((e) => Map<String, dynamic>.from(e as Map))
            .toList();
        final existingIds = _polls.map((p) => p['id'] as int).toSet();
        final uniqueOlder = older.where((p) => !existingIds.contains(p['id'] as int)).toList();
        setState(() {
          _polls = [...uniqueOlder, ..._polls];
          _hasMore = tl['has_more'] == true;
          _nextBeforeId = tl['next_before_id'] as int?;
        });
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (_scrollCtrl.hasClients) {
            final newExtent = _scrollCtrl.position.maxScrollExtent;
            _scrollCtrl.jumpTo(prevOffset + (newExtent - prevExtent));
          }
        });
      }
    } catch (_) {} finally {
      if (mounted) setState(() => _loadingMore = false);
    }
  }

  void _scrollToBottom() {
    if (_scrollCtrl.hasClients) {
      _scrollCtrl.jumpTo(_scrollCtrl.position.maxScrollExtent);
    }
  }

  Future<void> _uploadGroupIcon() async {
    final picked = await ImagePicker().pickImage(source: ImageSource.gallery, maxWidth: 800);
    if (picked == null) return;
    try {
      final res = await ref.read(apiClientProvider).uploadFile(
        '/api/v1/groups/${widget.code}/image/',
        field: 'image',
        filePath: picked.path,
      );
      if (res is Map && mounted) {
        setState(() => _group['image_url'] = res['image_url']);
        ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('Group icon updated')));
      }
    } on ApiException catch (e) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(e.detail)));
    }
  }

  void _snack(String msg) {
    if (mounted) {
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(msg)));
    }
  }

  Future<void> _saveVoteItems(Map<String, dynamic> poll, List<Map<String, dynamic>> items) async {
    try {
      await ref.read(apiClientProvider).post(
        '/api/v1/groups/${widget.code}/polls/${poll['id']}/vote/',
        data: {'items': items},
      );
      await _refreshLatest();
    } on ApiException catch (e) {
      _snack(e.detail);
    }
  }

  Future<void> _markNotToday(Map<String, dynamic> poll) async {
    try {
      await ref.read(apiClientProvider).post(
        '/api/v1/groups/${widget.code}/polls/${poll['id']}/vote/',
        data: {'choice': 'skip'},
      );
      await _refreshLatest();
    } on ApiException catch (e) {
      _snack(e.detail);
    }
  }

  Future<void> _closePoll(Map<String, dynamic> poll) async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Close poll & generate bill?'),
        content: const Text('Members will no longer be able to change votes, and the bill split will be created.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Close & bill')),
        ],
      ),
    );
    if (ok != true) return;
    try {
      await ref.read(apiClientProvider).post('/api/v1/groups/${widget.code}/polls/${poll['id']}/close/');
      await _refreshLatest();
    } on ApiException catch (e) {
      _snack(e.detail);
    }
  }

  Future<void> _extendPoll(Map<String, dynamic> poll) async {
    try {
      await ref.read(apiClientProvider).post('/api/v1/groups/${widget.code}/polls/${poll['id']}/extend/');
      _snack('Added 15 minutes');
      await _refreshLatest();
    } on ApiException catch (e) {
      _snack(e.detail);
    }
  }

  Future<void> _paidOfflineAndRespin(Map<String, dynamic> poll) async {
    final pname = (poll['payer']?['name'] ?? 'this payer').toString();
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Mark paid offline & re-spin?'),
        content: Text('$pname will be marked paid offline for this round and excluded from the new live spin.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Re-spin')),
        ],
      ),
    );
    if (ok != true) return;
    try {
      await ref.read(apiClientProvider).post(
        '/api/v1/groups/${widget.code}/polls/${poll['id']}/repick/',
        data: {'mode': 'paid_offline', 'reason': 'Marked paid offline by admin'},
      );
    } on ApiException catch (e) {
      _snack(e.detail);
    }
  }

  Future<void> _deletePoll(Map<String, dynamic> poll) async {
    final confirmCtrl = TextEditingController();
    final reasonCtrl = TextEditingController();
    final requiresTyped = poll['bill'] != null;
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Delete poll?'),
        content: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Text('This removes ${poll['title']} from timeline, dues, and turn order.'),
            const SizedBox(height: 10),
            TextField(
              controller: reasonCtrl,
              decoration: const InputDecoration(labelText: 'Reason (optional)'),
            ),
            if (requiresTyped) ...[
              const SizedBox(height: 10),
              TextField(
                controller: confirmCtrl,
                decoration: const InputDecoration(labelText: 'Type DELETE if payments exist'),
              ),
            ],
          ],
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
          FilledButton(
            style: FilledButton.styleFrom(backgroundColor: ChaiColors.red, foregroundColor: Colors.white),
            onPressed: () => Navigator.pop(ctx, true),
            child: const Text('Delete'),
          ),
        ],
      ),
    );
    if (ok != true) return;
    try {
      await ref.read(apiClientProvider).delete(
        '/api/v1/polls/${poll['id']}/',
        data: {'reason': reasonCtrl.text.trim(), 'confirm_text': confirmCtrl.text.trim()},
      );
      setState(() => _polls.removeWhere((p) => p['id'] == poll['id']));
      _snack('Poll deleted');
      await _refreshLatest();
    } on ApiException catch (e) {
      _snack(e.detail);
    }
  }

  Future<void> _showAddItemDialog(Map<String, dynamic> poll) async {
    final nameCtrl = TextEditingController();
    final priceCtrl = TextEditingController();
    String category = 'snacks';
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setS) => AlertDialog(
          title: const Text('Add item to this poll'),
          content: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              const Text(
                'This item is only for this poll. Everyone in the group can vote for it.',
                style: TextStyle(fontSize: 12),
              ),
              const SizedBox(height: 12),
              TextField(
                controller: nameCtrl,
                decoration: const InputDecoration(labelText: 'Item name', hintText: 'e.g. Egg Puff'),
              ),
              const SizedBox(height: 10),
              TextField(
                controller: priceCtrl,
                keyboardType: const TextInputType.numberWithOptions(decimal: true),
                decoration: const InputDecoration(labelText: 'Rate (Rs.)', hintText: 'e.g. 20'),
              ),
              const SizedBox(height: 10),
              DropdownButtonFormField<String>(
                initialValue: category,
                decoration: const InputDecoration(labelText: 'Category'),
                items: const [
                  DropdownMenuItem(value: 'snacks', child: Text('Snacks')),
                  DropdownMenuItem(value: 'tea', child: Text('Tea')),
                  DropdownMenuItem(value: 'coffee', child: Text('Coffee')),
                  DropdownMenuItem(value: 'beverage', child: Text('Beverage')),
                  DropdownMenuItem(value: 'other', child: Text('Other')),
                ],
                onChanged: (v) => setS(() => category = v ?? 'snacks'),
              ),
            ],
          ),
          actions: [
            TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
            FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Add to poll')),
          ],
        ),
      ),
    );
    if (ok != true) return;
    try {
      await ref.read(apiClientProvider).post(
        '/api/v1/groups/${widget.code}/polls/${poll['id']}/items/',
        data: {
          'name': nameCtrl.text.trim(),
          'price': priceCtrl.text.trim(),
          'category': category,
        },
      );
      _snack('Item added to this poll');
      await _refreshLatest();
    } on ApiException catch (e) {
      _snack(e.detail);
    }
  }

  Future<void> _showStartPollSheet() async {
    final nameCtrl = TextEditingController(text: 'Tea now');
    String duration = '60';
    bool notify = true;
    bool counts = true;
    await showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      shape: const RoundedRectangleBorder(borderRadius: BorderRadius.vertical(top: Radius.circular(20))),
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setS) => Padding(
          padding: EdgeInsets.fromLTRB(20, 20, 20, MediaQuery.of(ctx).viewInsets.bottom + 24),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Text('Start a poll now', style: Theme.of(ctx).textTheme.titleMedium?.copyWith(fontWeight: FontWeight.w800)),
              const SizedBox(height: 12),
              TextField(controller: nameCtrl, decoration: const InputDecoration(labelText: 'Poll name')),
              const SizedBox(height: 12),
              const Text('Close automatically after', style: TextStyle(fontWeight: FontWeight.w600, fontSize: 13)),
              const SizedBox(height: 8),
              Wrap(
                spacing: 8,
                children: ['15', '30', '60', '120'].map((d) {
                  final label = d == '60' ? '1 hour' : (d == '120' ? '2 hours' : '$d min');
                  return ChoiceChip(
                    label: Text(label),
                    selected: duration == d,
                    onSelected: (_) => setS(() => duration = d),
                  );
                }).toList(),
              ),
              SwitchListTile(
                contentPadding: EdgeInsets.zero,
                title: const Text('Email group members'),
                value: notify,
                onChanged: (v) => setS(() => notify = v),
              ),
              SwitchListTile(
                contentPadding: EdgeInsets.zero,
                title: const Text('Counts toward turn order'),
                value: counts,
                onChanged: (v) => setS(() => counts = v),
              ),
              const SizedBox(height: 8),
              FilledButton(
                onPressed: () async {
                  Navigator.pop(ctx);
                  try {
                    await ref.read(apiClientProvider).post(
                      '/api/v1/groups/${widget.code}/polls/start-now/',
                      data: {
                        'name': nameCtrl.text.trim().isEmpty ? 'Tea now' : nameCtrl.text.trim(),
                        'duration': duration,
                        'notify': notify,
                        'counts_toward_rotation': counts,
                      },
                    );
                    await _refreshLatest(scrollDown: true);
                  } on ApiException catch (e) {
                    _snack(e.detail);
                  }
                },
                child: const Text('Start & spin for payer'),
              ),
            ],
          ),
        ),
      ),
    );
  }

  Future<void> _showPendingDuesSheet() async {
    final unpaid = (_pendingDues['unpaid_polls'] as List? ?? [])
        .map((e) => Map<String, dynamic>.from(e as Map))
        .toList();
    await showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      shape: const RoundedRectangleBorder(borderRadius: BorderRadius.vertical(top: Radius.circular(20))),
      builder: (ctx) => SafeArea(
        child: Padding(
          padding: const EdgeInsets.all(20),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Text('Your pending dues', style: Theme.of(ctx).textTheme.titleLarge?.copyWith(fontWeight: FontWeight.w800)),
              const SizedBox(height: 4),
              Text('Total owed: ${formatRs(_pendingDues['total_i_owe'])} across ${unpaid.length} poll(s)'),
              const SizedBox(height: 12),
              Flexible(
                child: ListView.separated(
                  shrinkWrap: true,
                  itemCount: unpaid.length,
                  separatorBuilder: (_, __) => const SizedBox(height: 8),
                  itemBuilder: (_, i) {
                    final u = unpaid[i];
                    final upiUrl = (u['upi_url'] ?? '').toString();
                    return Card(
                      child: Padding(
                        padding: const EdgeInsets.all(12),
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Row(
                              mainAxisAlignment: MainAxisAlignment.spaceBetween,
                              children: [
                                Expanded(
                                  child: Text(
                                    (u['title'] ?? '').toString(),
                                    style: const TextStyle(fontWeight: FontWeight.w700),
                                  ),
                                ),
                                Text(
                                  formatRs(u['amount']),
                                  style: const TextStyle(color: ChaiColors.red, fontWeight: FontWeight.w800),
                                ),
                              ],
                            ),
                            Text('Pay ${u['payer_name']} · ${u['item_name']}', style: const TextStyle(fontSize: 12)),
                            const SizedBox(height: 8),
                            Wrap(
                              spacing: 8,
                              children: [
                                if (upiUrl.isNotEmpty)
                                  FilledButton(
                                    style: FilledButton.styleFrom(minimumSize: const Size(0, 36)),
                                    onPressed: () async {
                                      final ok = await launchUrl(
                                        Uri.parse(upiUrl),
                                        mode: LaunchMode.externalApplication,
                                      );
                                      if (!ok && mounted) {
                                        _snack('No UPI app could open this link — open split for QR code.');
                                      }
                                    },
                                    child: const Text('Pay UPI'),
                                  ),
                                OutlinedButton(
                                  style: OutlinedButton.styleFrom(minimumSize: const Size(0, 36)),
                                  onPressed: () {
                                    Navigator.pop(ctx);
                                    context.push('/bills/${u['bill_id']}/split').then((_) => _refreshLatest());
                                  },
                                  child: const Text('Open split'),
                                ),
                              ],
                            ),
                          ],
                        ),
                      ),
                    );
                  },
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _buildPollCard(Map<String, dynamic> poll) {
    final theme = Theme.of(context);
    final pollId = poll['id'] as int;
    final isOpen = poll['status'] == 'open';
    final expanded = _expandedPolls.contains(pollId);
    final payer = poll['payer'] is Map ? Map<String, dynamic>.from(poll['payer'] as Map) : null;
    final isPayer = payer?['is_me'] == true;
    final items = (poll['items'] as List? ?? []).map((e) => Map<String, dynamic>.from(e as Map)).toList();
    final members = (poll['members'] as List? ?? []).map((e) => Map<String, dynamic>.from(e as Map)).toList();
    final bill = poll['bill'] is Map ? Map<String, dynamic>.from(poll['bill'] as Map) : null;
    final summary = poll['order_summary'] is Map ? Map<String, dynamic>.from(poll['order_summary'] as Map) : null;
    final summaryItems = (summary?['items'] as List? ?? []).map((e) => Map<String, dynamic>.from(e as Map)).toList();

    final myVote = poll['my_vote'] is Map ? Map<String, dynamic>.from(poll['my_vote'] as Map) : null;
    final myItems = (myVote?['items'] as List? ?? []).map((e) => Map<String, dynamic>.from(e as Map)).toList();
    final mySkip = myVote?['is_skip'] == true;

    Map<String, dynamic>? findMyItem(dynamic itemId) {
      for (final x in myItems) {
        if (x['item_id'].toString() == itemId.toString()) return x;
      }
      return null;
    }

    return Card(
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(14),
        side: BorderSide(
          color: isOpen ? ChaiColors.green : theme.colorScheme.outline,
          width: isOpen ? 1.6 : 1,
        ),
      ),
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            // Header row (tap to expand/shrink)
            InkWell(
              onTap: () => setState(() {
                if (expanded) {
                  _expandedPolls.remove(pollId);
                } else {
                  _expandedPolls.add(pollId);
                }
              }),
              child: Row(
                children: [
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Wrap(
                          spacing: 6,
                          crossAxisAlignment: WrapCrossAlignment.center,
                          children: [
                            Text(
                              (poll['title'] ?? '').toString(),
                              style: const TextStyle(fontWeight: FontWeight.w800, fontSize: 16),
                            ),
                            Container(
                              padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 2),
                              decoration: BoxDecoration(
                                color: isOpen ? ChaiColors.green : theme.colorScheme.surfaceContainerHighest,
                                borderRadius: BorderRadius.circular(999),
                              ),
                              child: Text(
                                isOpen ? 'Open' : 'Closed',
                                style: TextStyle(
                                  fontSize: 11,
                                  fontWeight: FontWeight.w700,
                                  color: isOpen ? Colors.white : theme.colorScheme.onSurfaceVariant,
                                ),
                              ),
                            ),
                            if (!expanded && bill?['is_unpaid_by_me'] == true)
                              Container(
                                padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 2),
                                decoration: BoxDecoration(
                                  color: ChaiColors.orange,
                                  borderRadius: BorderRadius.circular(999),
                                ),
                                child: const Text(
                                  'Unpaid',
                                  style: TextStyle(fontSize: 10, fontWeight: FontWeight.w700, color: ChaiColors.textLight),
                                ),
                              ),
                          ],
                        ),
                        const SizedBox(height: 2),
                        Text(
                          '${isOpen ? '${formatRelativeDeadline(poll['closes_at']?.toString())} · closes ${formatTime12h(poll['closes_at']?.toString())}' : 'Closed ${formatTime12h(poll['closes_at']?.toString())}'}${payer != null ? ' · ${isPayer ? 'You pay' : '${payer['name']} pays'}' : ''}',
                          style: TextStyle(fontSize: 12, color: theme.colorScheme.onSurfaceVariant),
                        ),
                      ],
                    ),
                  ),
                  if (_isAdmin)
                    PopupMenuButton<String>(
                      onSelected: (val) {
                        if (val == 'extend') _extendPoll(poll);
                        if (val == 'close') _closePoll(poll);
                        if (val == 'respin') _paidOfflineAndRespin(poll);
                        if (val == 'delete') _deletePoll(poll);
                        if (val == 'share') Share.share('${_group['name']} · ${poll['title']}');
                        if (val == 'split' && bill != null) context.push('/bills/${bill['id']}/split');
                      },
                      itemBuilder: (_) => [
                        const PopupMenuItem(value: 'share', child: Text('Share')),
                        if (isOpen) const PopupMenuItem(value: 'extend', child: Text('Give 15 more min')),
                        if (isOpen) const PopupMenuItem(value: 'close', child: Text('Close & bill')),
                        if (payer != null && bill?['is_locked'] != true)
                          const PopupMenuItem(value: 'respin', child: Text('Paid offline · Re-spin')),
                        if (bill != null) const PopupMenuItem(value: 'split', child: Text('Open split')),
                        const PopupMenuItem(
                          value: 'delete',
                          child: Text('Delete poll', style: TextStyle(color: ChaiColors.red)),
                        ),
                      ],
                    ),
                  Icon(expanded ? Icons.expand_less : Icons.expand_more),
                ],
              ),
            ),

            if (expanded) ...[
              const SizedBox(height: 10),
              // Payer strip
              if (payer != null)
                Container(
                  padding: const EdgeInsets.all(10),
                  decoration: BoxDecoration(
                    color: theme.colorScheme.surfaceContainerHighest,
                    borderRadius: BorderRadius.circular(10),
                    border: Border.all(color: theme.colorScheme.outline),
                  ),
                  child: Row(
                    children: [
                      ChaiAvatar(
                        name: (payer['name'] ?? '?').toString(),
                        imageUrl: payer['avatar_url'] as String?,
                        radius: 16,
                      ),
                      const SizedBox(width: 10),
                      Expanded(
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Text(
                              isPayer ? 'You pay today!' : '${payer['name']} pays today',
                              style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 13),
                            ),
                            Text(
                              isPayer && isOpen
                                  ? "As payer, you can't mark Not today."
                                  : (payer['kind'] ?? 'Picked').toString(),
                              style: TextStyle(fontSize: 11, color: theme.colorScheme.onSurfaceVariant),
                            ),
                          ],
                        ),
                      ),
                      if (_isAdmin && bill?['is_locked'] != true)
                        TextButton(
                          onPressed: () => _paidOfflineAndRespin(poll),
                          child: const Text('Re-spin', style: TextStyle(fontSize: 12)),
                        ),
                    ],
                  ),
                ),

              // Open poll items
              if (isOpen) ...[
                const SizedBox(height: 10),
                Wrap(
                  spacing: 8,
                  runSpacing: 8,
                  children: items.map((it) {
                    final mine = findMyItem(it['id']);
                    final qty = (mine?['quantity'] as num?)?.toInt() ?? 0;
                    final nsQty = (mine?['without_sugar_qty'] as num?)?.toInt() ?? 0;
                    final isBev = it['has_sugar_option'] == true;
                    final selected = qty > 0;
                    return InkWell(
                      borderRadius: BorderRadius.circular(10),
                      onTap: () {
                        final next = List<Map<String, dynamic>>.from(myItems);
                        if (selected) {
                          next.removeWhere((x) => x['item_id'].toString() == it['id'].toString());
                        } else {
                          next.add({'item_id': it['id'].toString(), 'quantity': 1, 'without_sugar_qty': 0});
                        }
                        _saveVoteItems(poll, next);
                      },
                      child: Container(
                        width: 155,
                        padding: const EdgeInsets.all(10),
                        decoration: BoxDecoration(
                          color: selected
                              ? theme.colorScheme.surface
                              : theme.colorScheme.surfaceContainerHighest,
                          borderRadius: BorderRadius.circular(10),
                          border: Border.all(
                            color: selected ? ChaiColors.green : theme.colorScheme.outline,
                            width: selected ? 2 : 1,
                          ),
                        ),
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Row(
                              mainAxisAlignment: MainAxisAlignment.spaceBetween,
                              children: [
                                Expanded(
                                  child: Text(
                                    '${selected ? '✓ ' : ''}${it['name']}',
                                    maxLines: 1,
                                    overflow: TextOverflow.ellipsis,
                                    style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 13),
                                  ),
                                ),
                                Text(
                                  formatRs(it['price']),
                                  style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 11, color: ChaiColors.chai),
                                ),
                              ],
                            ),
                            if (selected) ...[
                              const SizedBox(height: 6),
                              Row(
                                mainAxisAlignment: MainAxisAlignment.spaceBetween,
                                children: [
                                  const Text('Qty', style: TextStyle(fontSize: 11)),
                                  Row(
                                    children: [
                                      _miniBtn('−', () {
                                        final next = List<Map<String, dynamic>>.from(myItems);
                                        final idx = next.indexWhere((x) => x['item_id'].toString() == it['id'].toString());
                                        if (idx >= 0) {
                                          if (qty <= 1) {
                                            next.removeAt(idx);
                                          } else {
                                            next[idx] = {
                                              ...next[idx],
                                              'quantity': qty - 1,
                                              'without_sugar_qty': nsQty.clamp(0, qty - 1),
                                            };
                                          }
                                          _saveVoteItems(poll, next);
                                        }
                                      }),
                                      Padding(
                                        padding: const EdgeInsets.symmetric(horizontal: 6),
                                        child: Text('$qty', style: const TextStyle(fontWeight: FontWeight.w800)),
                                      ),
                                      _miniBtn('+', () {
                                        final next = List<Map<String, dynamic>>.from(myItems);
                                        final idx = next.indexWhere((x) => x['item_id'].toString() == it['id'].toString());
                                        if (idx >= 0 && qty < 5) {
                                          next[idx] = {...next[idx], 'quantity': qty + 1};
                                          _saveVoteItems(poll, next);
                                        }
                                      }),
                                    ],
                                  ),
                                ],
                              ),
                              if (isBev) ...[
                                const SizedBox(height: 6),
                                if (qty == 1)
                                  Row(
                                    children: [
                                      Expanded(
                                        child: _sugarPill('With', nsQty == 0, ChaiColors.green, () {
                                          final next = List<Map<String, dynamic>>.from(myItems);
                                          final idx = next.indexWhere((x) => x['item_id'].toString() == it['id'].toString());
                                          if (idx >= 0) {
                                            next[idx] = {...next[idx], 'without_sugar_qty': 0};
                                            _saveVoteItems(poll, next);
                                          }
                                        }),
                                      ),
                                      const SizedBox(width: 4),
                                      Expanded(
                                        child: _sugarPill('No sugar', nsQty > 0, ChaiColors.orange, () {
                                          final next = List<Map<String, dynamic>>.from(myItems);
                                          final idx = next.indexWhere((x) => x['item_id'].toString() == it['id'].toString());
                                          if (idx >= 0) {
                                            next[idx] = {...next[idx], 'without_sugar_qty': 1};
                                            _saveVoteItems(poll, next);
                                          }
                                        }),
                                      ),
                                    ],
                                  )
                                else
                                  Row(
                                    mainAxisAlignment: MainAxisAlignment.spaceBetween,
                                    children: [
                                      const Text('No sugar', style: TextStyle(fontSize: 11)),
                                      Row(
                                        children: [
                                          _miniBtn('−', () {
                                            if (nsQty <= 0) return;
                                            final next = List<Map<String, dynamic>>.from(myItems);
                                            final idx = next.indexWhere((x) => x['item_id'].toString() == it['id'].toString());
                                            if (idx >= 0) {
                                              next[idx] = {...next[idx], 'without_sugar_qty': nsQty - 1};
                                              _saveVoteItems(poll, next);
                                            }
                                          }),
                                          Padding(
                                            padding: const EdgeInsets.symmetric(horizontal: 4),
                                            child: Text('$nsQty', style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 12)),
                                          ),
                                          _miniBtn('+', () {
                                            if (nsQty >= qty) return;
                                            final next = List<Map<String, dynamic>>.from(myItems);
                                            final idx = next.indexWhere((x) => x['item_id'].toString() == it['id'].toString());
                                            if (idx >= 0) {
                                              next[idx] = {...next[idx], 'without_sugar_qty': nsQty + 1};
                                              _saveVoteItems(poll, next);
                                            }
                                          }),
                                        ],
                                      ),
                                    ],
                                  ),
                              ],
                            ],
                          ],
                        ),
                      ),
                    );
                  }).toList(),
                ),
                const SizedBox(height: 10),
                Wrap(
                  spacing: 8,
                  runSpacing: 6,
                  children: [
                    if (!isPayer)
                      OutlinedButton(
                        style: OutlinedButton.styleFrom(
                          minimumSize: const Size(0, 36),
                          backgroundColor: mySkip ? ChaiColors.green : null,
                          foregroundColor: mySkip ? Colors.white : null,
                        ),
                        onPressed: () => _markNotToday(poll),
                        child: Text(mySkip ? '✓ Not today' : 'Not today'),
                      ),
                    OutlinedButton.icon(
                      style: OutlinedButton.styleFrom(minimumSize: const Size(0, 36)),
                      onPressed: () => _showAddItemDialog(poll),
                      icon: const Icon(Icons.add, size: 16),
                      label: const Text('Add item'),
                    ),
                    if (_isAdmin || isPayer)
                      FilledButton(
                        style: FilledButton.styleFrom(minimumSize: const Size(0, 36)),
                        onPressed: () => _closePoll(poll),
                        child: const Text('Close & bill'),
                      ),
                  ],
                ),
              ],

              // Closed bill summary
              if (!isOpen && bill != null) ...[
                const SizedBox(height: 10),
                Container(
                  padding: const EdgeInsets.all(10),
                  decoration: BoxDecoration(
                    color: theme.colorScheme.surfaceContainerHighest,
                    borderRadius: BorderRadius.circular(10),
                    border: Border.all(color: theme.colorScheme.outline),
                  ),
                  child: Row(
                    children: [
                      Expanded(
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Text('Bill total: ${formatRs(bill['total_amount'])}', style: const TextStyle(fontWeight: FontWeight.w700)),
                            Text(
                              bill['is_payer'] == true
                                  ? (bill['unpaid_count'] == 0 ? 'Everyone paid ✓' : '${bill['unpaid_count']} yet to pay')
                                  : (bill['is_unpaid_by_me'] == true
                                      ? 'You owe ${formatRs(bill['my_amount'])}'
                                      : (bill['my_amount'] != null ? 'You paid ✓' : 'Did not order')),
                              style: TextStyle(fontSize: 12, color: theme.colorScheme.onSurfaceVariant),
                            ),
                          ],
                        ),
                      ),
                      FilledButton.tonal(
                        onPressed: () => context.push('/bills/${bill['id']}/split').then((_) => _refreshLatest()),
                        child: const Text('Open split'),
                      ),
                    ],
                  ),
                ),
              ],

              // Counter Order Summary
              if (summaryItems.isNotEmpty) ...[
                const SizedBox(height: 10),
                Container(
                  padding: const EdgeInsets.all(10),
                  decoration: BoxDecoration(
                    color: theme.colorScheme.surfaceContainerHighest,
                    borderRadius: BorderRadius.circular(10),
                    border: Border.all(color: theme.colorScheme.outline),
                  ),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Row(
                        mainAxisAlignment: MainAxisAlignment.spaceBetween,
                        children: [
                          Text(
                            'Order summary · ${summary?['total_items'] ?? 0} item(s)',
                            style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 12),
                          ),
                          InkWell(
                            onTap: () {
                              final txt = (summary?['copy_text'] ?? '').toString();
                              if (txt.isNotEmpty) {
                                Clipboard.setData(ClipboardData(text: txt));
                                _snack('Order summary copied');
                              }
                            },
                            child: const Text('Copy', style: TextStyle(fontWeight: FontWeight.w700, fontSize: 12, color: ChaiColors.chai)),
                          ),
                        ],
                      ),
                      const SizedBox(height: 4),
                      ...summaryItems.map((sr) => Text(
                            (sr['summary_text'] ?? '').toString(),
                            style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 13),
                          )),
                    ],
                  ),
                ),
              ],

              // Expandable member orders
              const SizedBox(height: 8),
              InkWell(
                onTap: () => setState(() {
                  if (_expandedOrders.contains(pollId)) {
                    _expandedOrders.remove(pollId);
                  } else {
                    _expandedOrders.add(pollId);
                  }
                }),
                child: Text(
                  '${poll['voted_count'] ?? 0} of ${poll['total_members'] ?? 0} voted ${_expandedOrders.contains(pollId) ? '▴ Hide' : '▾ See orders'}',
                  style: TextStyle(fontSize: 12, fontWeight: FontWeight.w700, color: theme.colorScheme.onSurfaceVariant),
                ),
              ),
              if (_expandedOrders.contains(pollId)) ...[
                const SizedBox(height: 6),
                ...members.map((m) => Padding(
                      padding: const EdgeInsets.symmetric(vertical: 2),
                      child: Row(
                        mainAxisAlignment: MainAxisAlignment.spaceBetween,
                        children: [
                          Text(
                            '${m['name']}${m['is_payer'] == true ? ' (Payer)' : (m['is_admin'] == true ? ' (Admin)' : '')}',
                            style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w700),
                          ),
                          Flexible(
                            child: Text(
                              (m['choice'] ?? '').toString(),
                              overflow: TextOverflow.ellipsis,
                              style: TextStyle(fontSize: 12, color: theme.colorScheme.onSurfaceVariant),
                            ),
                          ),
                        ],
                      ),
                    )),
              ],
            ],
          ],
        ),
      ),
    );
  }

  Widget _miniBtn(String label, VoidCallback onTap) {
    return InkWell(
      onTap: onTap,
      borderRadius: BorderRadius.circular(6),
      child: Container(
        width: 24,
        height: 24,
        alignment: Alignment.center,
        decoration: BoxDecoration(
          borderRadius: BorderRadius.circular(6),
          border: Border.all(color: Theme.of(context).colorScheme.outline),
        ),
        child: Text(label, style: const TextStyle(fontWeight: FontWeight.w800)),
      ),
    );
  }

  Widget _sugarPill(String label, bool active, Color activeColor, VoidCallback onTap) {
    return InkWell(
      onTap: onTap,
      borderRadius: BorderRadius.circular(999),
      child: Container(
        padding: const EdgeInsets.symmetric(vertical: 3),
        alignment: Alignment.center,
        decoration: BoxDecoration(
          color: active ? activeColor : Colors.transparent,
          borderRadius: BorderRadius.circular(999),
          border: Border.all(color: active ? activeColor : Theme.of(context).colorScheme.outline),
        ),
        child: Text(
          label,
          style: TextStyle(
            fontSize: 10,
            fontWeight: FontWeight.w700,
            color: active ? (activeColor == ChaiColors.orange ? ChaiColors.textLight : Colors.white) : null,
          ),
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final unpaidCount = (_pendingDues['unpaid_poll_count'] as num?)?.toInt() ?? 0;

    return Scaffold(
      appBar: AppBar(
        titleSpacing: 0,
        title: InkWell(
          onTap: () => context.push('/groups/${widget.code}/info').then((_) => _loadInitial()),
          child: Row(
            children: [
              GestureDetector(
                onTap: _isAdmin ? _uploadGroupIcon : null,
                child: ChaiAvatar(
                  name: (_group['name'] ?? 'G').toString(),
                  imageUrl: _group['image_url'] as String?,
                  radius: 18,
                ),
              ),
              const SizedBox(width: 10),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      (_group['name'] ?? widget.code).toString(),
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(fontWeight: FontWeight.w800, fontSize: 16),
                    ),
                    Text(
                      '$_memberCount member${_memberCount == 1 ? '' : 's'} · Tap for info',
                      style: const TextStyle(fontSize: 11),
                    ),
                  ],
                ),
              ),
            ],
          ),
        ),
        actions: [
          IconButton(
            tooltip: 'Menu',
            icon: const Icon(Icons.restaurant_menu_rounded),
            onPressed: () => context.push('/groups/${widget.code}/menu'),
          ),
          PopupMenuButton<String>(
            onSelected: (v) => context.push('/groups/${widget.code}/$v'),
            itemBuilder: (_) => const [
              PopupMenuItem(value: 'turns', child: Text('Turn order')),
              PopupMenuItem(value: 'dues', child: Text('Dues ledger')),
              PopupMenuItem(value: 'history', child: Text('Bill history')),
              PopupMenuItem(value: 'info', child: Text('Group info')),
            ],
          ),
        ],
      ),
      body: Column(
        children: [
          if (!_wsConnected)
            Container(
              width: double.infinity,
              color: ChaiColors.red,
              padding: const EdgeInsets.symmetric(vertical: 4),
              child: const Text(
                'Live connection lost — reconnecting...',
                textAlign: TextAlign.center,
                style: TextStyle(color: Colors.white, fontSize: 12, fontWeight: FontWeight.w700),
              ),
            ),
          if (unpaidCount > 0)
            InkWell(
              onTap: _showPendingDuesSheet,
              child: Container(
                width: double.infinity,
                color: ChaiColors.mustard,
                padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 9),
                child: Row(
                  mainAxisAlignment: MainAxisAlignment.spaceBetween,
                  children: [
                    Text(
                      'Pending dues: ${formatRs(_pendingDues['total_i_owe'])} ($unpaidCount unpaid poll${unpaidCount == 1 ? '' : 's'})',
                      style: const TextStyle(color: ChaiColors.textLight, fontWeight: FontWeight.w800, fontSize: 13),
                    ),
                    const Text(
                      'View →',
                      style: TextStyle(color: ChaiColors.textLight, fontWeight: FontWeight.w800, decoration: TextDecoration.underline),
                    ),
                  ],
                ),
              ),
            ),
          Expanded(
            child: _loading
                ? const LoadingSkeleton()
                : _error != null
                    ? ErrorState(message: _error!, onRetry: _loadInitial)
                    : _polls.isEmpty
                        ? EmptyState(
                            icon: Icons.coffee_rounded,
                            title: 'No polls yet',
                            message: _isAdmin
                                ? 'Tap below to start a poll and spin for today\'s payer.'
                                : 'Waiting for the group admin to start a poll.',
                          )
                        : RefreshIndicator(
                            onRefresh: _refreshLatest,
                            child: ListView.builder(
                              controller: _scrollCtrl,
                              padding: const EdgeInsets.all(12),
                              itemCount: _polls.length + (_hasMore ? 1 : 0),
                              itemBuilder: (_, idx) {
                                if (_hasMore && idx == 0) {
                                  return Center(
                                    child: TextButton(
                                      onPressed: _loadingMore ? null : _loadMore,
                                      child: Text(_loadingMore ? 'Loading...' : '↑ Load earlier polls'),
                                    ),
                                  );
                                }
                                final i = _hasMore ? idx - 1 : idx;
                                final p = _polls[i];
                                final showDate = i == 0 || _polls[i - 1]['date'] != p['date'];
                                return Column(
                                  crossAxisAlignment: CrossAxisAlignment.stretch,
                                  children: [
                                    if (showDate)
                                      Center(
                                        child: Container(
                                          margin: const EdgeInsets.symmetric(vertical: 8),
                                          padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 3),
                                          decoration: BoxDecoration(
                                            color: Theme.of(context).colorScheme.surface,
                                            borderRadius: BorderRadius.circular(999),
                                            border: Border.all(color: Theme.of(context).colorScheme.outline),
                                          ),
                                          child: Text(
                                            formatDateChip(p['date']?.toString()),
                                            style: const TextStyle(fontSize: 11, fontWeight: FontWeight.w700),
                                          ),
                                        ),
                                      ),
                                    Padding(
                                      padding: const EdgeInsets.only(bottom: 10),
                                      child: _buildPollCard(p),
                                    ),
                                  ],
                                );
                              },
                            ),
                          ),
          ),
          SafeArea(
            top: false,
            child: Container(
              padding: const EdgeInsets.all(12),
              decoration: BoxDecoration(
                color: Theme.of(context).colorScheme.surface,
                border: Border(top: BorderSide(color: Theme.of(context).colorScheme.outline)),
              ),
              child: _isAdmin
                  ? SizedBox(
                      width: double.infinity,
                      child: FilledButton.icon(
                        onPressed: _showStartPollSheet,
                        icon: const Icon(Icons.add),
                        label: const Text('Start a poll now (spin for payer)'),
                      ),
                    )
                  : const Text(
                      'New polls open automatically and spin live for the payer.',
                      textAlign: TextAlign.center,
                      style: TextStyle(fontSize: 12),
                    ),
            ),
          ),
        ],
      ),
    );
  }
}
