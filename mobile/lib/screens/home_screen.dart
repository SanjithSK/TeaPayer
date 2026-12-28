import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:image_picker/image_picker.dart';
import '../core/api_client.dart';
import '../core/theme.dart';
import '../core/utils.dart';
import '../providers/app_providers.dart';
import '../widgets/common.dart';

class HomeScreen extends ConsumerStatefulWidget {
  const HomeScreen({super.key});

  @override
  ConsumerState<HomeScreen> createState() => _HomeScreenState();
}

class _HomeScreenState extends ConsumerState<HomeScreen> {
  bool _loading = true;
  String? _error;
  List<Map<String, dynamic>> _groups = [];
  List<Map<String, dynamic>> _announcements = [];

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final data = await ref.read(apiClientProvider).get('/api/v1/home/');
      if (data is Map) {
        _groups = (data['groups'] as List? ?? [])
            .map((e) => Map<String, dynamic>.from(e as Map))
            .toList();
        _announcements = (data['announcements'] as List? ?? [])
            .map((e) => Map<String, dynamic>.from(e as Map))
            .toList();
      }
    } on ApiException catch (e) {
      _error = e.detail;
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  Future<void> _uploadGroupIcon(Map<String, dynamic> group) async {
    final picker = ImagePicker();
    final picked = await picker.pickImage(source: ImageSource.gallery, maxWidth: 800);
    if (picked == null) return;
    try {
      final res = await ref.read(apiClientProvider).uploadFile(
        '/api/v1/groups/${group['code']}/image/',
        field: 'image',
        filePath: picked.path,
      );
      if (res is Map && mounted) {
        setState(() {
          group['image_url'] = res['image_url'];
        });
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(content: Text('Group icon updated')),
        );
      }
    } on ApiException catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(e.detail)));
      }
    }
  }

  Future<void> _showCreateOrJoinSheet() async {
    final nameCtrl = TextEditingController(text: 'Office Tea');
    final codeCtrl = TextEditingController();
    await showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(20)),
      ),
      builder: (ctx) => Padding(
        padding: EdgeInsets.fromLTRB(
          20,
          20,
          20,
          MediaQuery.of(ctx).viewInsets.bottom + 24,
        ),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Text('Create a group', style: Theme.of(ctx).textTheme.titleMedium?.copyWith(fontWeight: FontWeight.w700)),
            const SizedBox(height: 10),
            Row(
              children: [
                Expanded(
                  child: TextField(
                    controller: nameCtrl,
                    decoration: const InputDecoration(hintText: 'Group name'),
                  ),
                ),
                const SizedBox(width: 8),
                FilledButton(
                  onPressed: () async {
                    final n = nameCtrl.text.trim();
                    if (n.length < 2) return;
                    Navigator.pop(ctx);
                    try {
                      final g = await ref.read(apiClientProvider).post(
                        '/api/v1/groups/',
                        data: {'name': n},
                      );
                      await _load();
                      if (mounted && g is Map && g['code'] != null) {
                        context.push('/groups/${g['code']}');
                      }
                    } on ApiException catch (e) {
                      if (mounted) {
                        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(e.detail)));
                      }
                    }
                  },
                  child: const Text('Create'),
                ),
              ],
            ),
            const SizedBox(height: 18),
            const Divider(),
            const SizedBox(height: 12),
            Text('Join with invite code', style: Theme.of(ctx).textTheme.titleMedium?.copyWith(fontWeight: FontWeight.w700)),
            const SizedBox(height: 10),
            Row(
              children: [
                Expanded(
                  child: TextField(
                    controller: codeCtrl,
                    decoration: const InputDecoration(hintText: 'Enter invite code'),
                  ),
                ),
                const SizedBox(width: 8),
                FilledButton.tonal(
                  onPressed: () async {
                    final c = codeCtrl.text.trim();
                    if (c.isEmpty) return;
                    Navigator.pop(ctx);
                    try {
                      final g = await ref.read(apiClientProvider).post(
                        '/api/v1/groups/join/',
                        data: {'invite_code': c},
                      );
                      await _load();
                      if (mounted && g is Map && g['code'] != null) {
                        context.push('/groups/${g['code']}');
                      }
                    } on ApiException catch (e) {
                      if (mounted) {
                        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(e.detail)));
                      }
                    }
                  },
                  child: const Text('Join'),
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final auth = ref.watch(authProvider);
    final theme = Theme.of(context);
    return Scaffold(
      appBar: AppBar(
        title: Row(
          children: [
            Container(
              width: 34,
              height: 34,
              decoration: BoxDecoration(
                color: ChaiColors.mustard,
                borderRadius: BorderRadius.circular(10),
              ),
              child: const Icon(Icons.coffee_rounded, size: 20, color: ChaiColors.textLight),
            ),
            const SizedBox(width: 10),
            const Text('ChaiRound', style: TextStyle(fontWeight: FontWeight.w900)),
          ],
        ),
        actions: [
          IconButton(
            tooltip: 'Profile',
            onPressed: () => context.push('/profile'),
            icon: ChaiAvatar(
              name: auth.displayName,
              imageUrl: auth.user?['avatar_url'] as String?,
              radius: 16,
            ),
          ),
          const SizedBox(width: 6),
        ],
      ),
      floatingActionButton: FloatingActionButton.extended(
        onPressed: _showCreateOrJoinSheet,
        backgroundColor: ChaiColors.orange,
        foregroundColor: ChaiColors.textLight,
        icon: const Icon(Icons.add),
        label: const Text('New', style: TextStyle(fontWeight: FontWeight.w700)),
      ),
      body: _loading
          ? const LoadingSkeleton()
          : _error != null
              ? ErrorState(message: _error!, onRetry: _load)
              : RefreshIndicator(
                  onRefresh: _load,
                  child: _groups.isEmpty
                      ? ListView(
                          children: [
                            const SizedBox(height: 80),
                            EmptyState(
                              icon: Icons.groups_rounded,
                              title: 'No groups yet',
                              message: 'Create a tea group or join one with an invite code.',
                              action: FilledButton.icon(
                                onPressed: _showCreateOrJoinSheet,
                                icon: const Icon(Icons.add),
                                label: const Text('Create or join'),
                              ),
                            ),
                          ],
                        )
                      : ListView.separated(
                          padding: const EdgeInsets.only(bottom: 96),
                          itemCount: _groups.length + _announcements.length,
                          separatorBuilder: (_, __) => Divider(
                            height: 1,
                            indent: 76,
                            color: theme.colorScheme.outline,
                          ),
                          itemBuilder: (context, index) {
                            if (index < _announcements.length) {
                              final a = _announcements[index];
                              return Container(
                                margin: const EdgeInsets.all(12),
                                padding: const EdgeInsets.all(12),
                                decoration: BoxDecoration(
                                  color: ChaiColors.mustard,
                                  borderRadius: BorderRadius.circular(12),
                                ),
                                child: Column(
                                  crossAxisAlignment: CrossAxisAlignment.start,
                                  children: [
                                    Text(
                                      (a['title'] ?? '').toString(),
                                      style: const TextStyle(
                                        color: ChaiColors.textLight,
                                        fontWeight: FontWeight.w800,
                                      ),
                                    ),
                                    Text(
                                      (a['message'] ?? '').toString(),
                                      style: const TextStyle(color: ChaiColors.textLight),
                                    ),
                                  ],
                                ),
                              );
                            }

                            final g = _groups[index - _announcements.length];
                            final isAdmin = g['is_admin'] == true;
                            final lp = g['latest_poll'] is Map
                                ? Map<String, dynamic>.from(g['latest_poll'] as Map)
                                : null;
                            final dueAmt = double.tryParse((g['pending_dues_amount'] ?? '0').toString()) ?? 0;
                            final subtitle = lp == null
                                ? '${g['member_count'] ?? 1} member(s) · No polls yet'
                                : '${lp['status'] == 'open' ? 'Open · ' : ''}${lp['title']}${(lp['payer_name'] ?? '').toString().isNotEmpty ? ' · ${lp['payer_name']} pays' : ''}';
                            final timeLabel = lp == null
                                ? ''
                                : (lp['date'] == DateTime.now().toIso8601String().substring(0, 10)
                                    ? formatTime12h(lp['opens_at']?.toString())
                                    : formatDateChip(lp['date']?.toString()));

                            return ListTile(
                              contentPadding: const EdgeInsets.symmetric(horizontal: 14, vertical: 6),
                              leading: GestureDetector(
                                onTap: isAdmin ? () => _uploadGroupIcon(g) : () => context.push('/groups/${g['code']}'),
                                child: Stack(
                                  children: [
                                    ChaiAvatar(
                                      name: (g['name'] ?? 'G').toString(),
                                      imageUrl: g['image_url'] as String?,
                                      radius: 25,
                                    ),
                                    if (isAdmin)
                                      Positioned(
                                        right: 0,
                                        bottom: 0,
                                        child: Container(
                                          width: 18,
                                          height: 18,
                                          decoration: BoxDecoration(
                                            color: ChaiColors.green,
                                            shape: BoxShape.circle,
                                            border: Border.all(color: theme.colorScheme.surface, width: 1.5),
                                          ),
                                          child: const Icon(Icons.edit, size: 10, color: Colors.white),
                                        ),
                                      ),
                                  ],
                                ),
                              ),
                              title: Row(
                                children: [
                                  Expanded(
                                    child: Text(
                                      (g['name'] ?? '').toString(),
                                      maxLines: 1,
                                      overflow: TextOverflow.ellipsis,
                                      style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 16),
                                    ),
                                  ),
                                  if (timeLabel.isNotEmpty)
                                    Text(
                                      timeLabel,
                                      style: TextStyle(fontSize: 12, color: theme.colorScheme.onSurfaceVariant),
                                    ),
                                ],
                              ),
                              subtitle: Padding(
                                padding: const EdgeInsets.only(top: 3),
                                child: Row(
                                  children: [
                                    Expanded(
                                      child: Text(
                                        subtitle,
                                        maxLines: 1,
                                        overflow: TextOverflow.ellipsis,
                                        style: TextStyle(color: theme.colorScheme.onSurfaceVariant, fontSize: 13),
                                      ),
                                    ),
                                    if (dueAmt > 0)
                                      Container(
                                        margin: const EdgeInsets.only(left: 6),
                                        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 2),
                                        decoration: BoxDecoration(
                                          color: ChaiColors.orange,
                                          borderRadius: BorderRadius.circular(999),
                                        ),
                                        child: Text(
                                          'Due ${formatRs(dueAmt)}',
                                          style: const TextStyle(
                                            color: ChaiColors.textLight,
                                            fontWeight: FontWeight.w700,
                                            fontSize: 11,
                                          ),
                                        ),
                                      ),
                                  ],
                                ),
                              ),
                              onTap: () => context.push('/groups/${g['code']}').then((_) => _load()),
                            );
                          },
                        ),
                ),
    );
  }
}
