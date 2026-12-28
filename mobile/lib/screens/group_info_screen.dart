import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:image_picker/image_picker.dart';
import 'package:share_plus/share_plus.dart';
import '../core/api_client.dart';
import '../core/theme.dart';
import '../providers/app_providers.dart';
import '../widgets/common.dart';

class GroupInfoScreen extends ConsumerStatefulWidget {
  final String code;
  const GroupInfoScreen({super.key, required this.code});

  @override
  ConsumerState<GroupInfoScreen> createState() => _GroupInfoScreenState();
}

class _GroupInfoScreenState extends ConsumerState<GroupInfoScreen> {
  bool _loading = true;
  String? _error;
  Map<String, dynamic> _info = {};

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
      final res = await ref.read(apiClientProvider).get('/api/v1/groups/${widget.code}/info/');
      if (res is Map) _info = Map<String, dynamic>.from(res);
    } on ApiException catch (e) {
      _error = e.detail;
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  Future<void> _uploadIcon() async {
    final picked = await ImagePicker().pickImage(source: ImageSource.gallery, maxWidth: 800);
    if (picked == null) return;
    try {
      await ref.read(apiClientProvider).uploadFile(
        '/api/v1/groups/${widget.code}/image/',
        field: 'image',
        filePath: picked.path,
      );
      await _load();
    } on ApiException catch (e) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(e.detail)));
    }
  }

  Future<void> _memberAction(Map<String, dynamic> m, String action) async {
    try {
      await ref.read(apiClientProvider).post(
        '/api/v1/groups/${widget.code}/settings/',
        data: {'action': action, 'member_id': m['id']},
      );
      await _load();
    } on ApiException catch (e) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(e.detail)));
    }
  }

  @override
  Widget build(BuildContext context) {
    final isAdmin = _info['is_admin'] == true;
    final inviteCode = (_info['invite_code'] ?? '').toString();
    final members = (_info['members'] as List? ?? [])
        .map((e) => Map<String, dynamic>.from(e as Map))
        .toList();

    return Scaffold(
      appBar: AppBar(title: const Text('Group info')),
      body: _loading
          ? const LoadingSkeleton()
          : _error != null
              ? ErrorState(message: _error!, onRetry: _load)
              : ListView(
                  padding: const EdgeInsets.all(16),
                  children: [
                    Card(
                      child: Padding(
                        padding: const EdgeInsets.all(20),
                        child: Column(
                          children: [
                            GestureDetector(
                              onTap: isAdmin ? _uploadIcon : null,
                              child: ChaiAvatar(
                                name: (_info['name'] ?? 'G').toString(),
                                imageUrl: _info['image_url_256'] as String? ?? _info['image_url'] as String?,
                                radius: 40,
                              ),
                            ),
                            const SizedBox(height: 12),
                            Text(
                              (_info['name'] ?? '').toString(),
                              style: Theme.of(context).textTheme.headlineSmall?.copyWith(fontWeight: FontWeight.w800),
                            ),
                            Text('${_info['members_count'] ?? members.length} member(s)'),
                            if (isAdmin)
                              TextButton.icon(
                                onPressed: _uploadIcon,
                                icon: const Icon(Icons.photo_camera_outlined, size: 16),
                                label: const Text('Change group icon'),
                              ),
                          ],
                        ),
                      ),
                    ),
                    if (_info['invite_enabled'] == true && inviteCode.isNotEmpty) ...[
                      const SizedBox(height: 12),
                      Card(
                        child: Padding(
                          padding: const EdgeInsets.all(16),
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Row(
                                mainAxisAlignment: MainAxisAlignment.spaceBetween,
                                children: [
                                  const Text('Invite friends', style: TextStyle(fontWeight: FontWeight.w800, fontSize: 16)),
                                  Chip(label: Text(inviteCode, style: const TextStyle(fontWeight: FontWeight.w800))),
                                ],
                              ),
                              const SizedBox(height: 8),
                              Wrap(
                                spacing: 8,
                                children: [
                                  OutlinedButton.icon(
                                    onPressed: () {
                                      Clipboard.setData(ClipboardData(text: inviteCode));
                                      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('Invite code copied!')));
                                    },
                                    icon: const Icon(Icons.copy, size: 16),
                                    label: const Text('Copy code'),
                                  ),
                                  FilledButton.icon(
                                    onPressed: () {
                                      Share.share('Join ${_info['name']} on ChaiRound! Invite code: $inviteCode');
                                    },
                                    icon: const Icon(Icons.share, size: 16),
                                    label: const Text('Share'),
                                  ),
                                ],
                              ),
                            ],
                          ),
                        ),
                      ),
                    ],
                    const SizedBox(height: 12),
                    Card(
                      child: Padding(
                        padding: const EdgeInsets.symmetric(vertical: 8),
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Padding(
                              padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 8),
                              child: Text('${members.length} members', style: const TextStyle(fontWeight: FontWeight.w800)),
                            ),
                            ...members.map((m) => ListTile(
                                  leading: ChaiAvatar(
                                    name: (m['name'] ?? '?').toString(),
                                    imageUrl: m['avatar_url'] as String?,
                                    radius: 20,
                                  ),
                                  title: Text(
                                    '${m['name']}${m['is_me'] == true ? ' (You)' : ''}',
                                    style: const TextStyle(fontWeight: FontWeight.w700),
                                  ),
                                  trailing: m['role'] == 'admin'
                                      ? Container(
                                          padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                                          decoration: BoxDecoration(
                                            borderRadius: BorderRadius.circular(999),
                                            border: Border.all(color: ChaiColors.green),
                                          ),
                                          child: const Text(
                                            'Group admin',
                                            style: TextStyle(color: ChaiColors.green, fontWeight: FontWeight.w700, fontSize: 11),
                                          ),
                                        )
                                      : (isAdmin && m['is_me'] != true
                                          ? PopupMenuButton<String>(
                                              onSelected: (act) => _memberAction(m, act),
                                              itemBuilder: (_) => const [
                                                PopupMenuItem(value: 'transfer_ownership', child: Text('Make group admin')),
                                                PopupMenuItem(
                                                  value: 'remove_member',
                                                  child: Text('Remove', style: TextStyle(color: ChaiColors.red)),
                                                ),
                                              ],
                                            )
                                          : null),
                                )),
                          ],
                        ),
                      ),
                    ),
                    if (!isAdmin) ...[
                      const SizedBox(height: 16),
                      OutlinedButton.icon(
                        onPressed: () async {
                          try {
                            await ref.read(apiClientProvider).post(
                              '/api/v1/groups/${widget.code}/settings/',
                              data: {'action': 'leave'},
                            );
                            if (context.mounted) context.go('/');
                          } on ApiException catch (e) {
                            if (context.mounted) {
                              ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(e.detail)));
                            }
                          }
                        },
                        icon: const Icon(Icons.exit_to_app, color: ChaiColors.red),
                        label: const Text('Leave group', style: TextStyle(color: ChaiColors.red)),
                      ),
                    ],
                  ],
                ),
    );
  }
}
