import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:image_picker/image_picker.dart';
import '../core/api_client.dart';
import '../core/theme.dart';
import '../providers/app_providers.dart';
import '../widgets/common.dart';

class ProfileScreen extends ConsumerStatefulWidget {
  const ProfileScreen({super.key});

  @override
  ConsumerState<ProfileScreen> createState() => _ProfileScreenState();
}

class _ProfileScreenState extends ConsumerState<ProfileScreen> {
  final _nameCtrl = TextEditingController();
  final _upiCtrl = TextEditingController();
  bool _pollOpened = true;
  bool _pollReminder = true;
  bool _payerPicked = true;
  bool _billReminder = true;
  bool _busy = false;

  @override
  void initState() {
    super.initState();
    final u = ref.read(authProvider).user;
    if (u != null) {
      _nameCtrl.text = (u['display_name'] ?? '').toString();
      _upiCtrl.text = (u['upi_id'] ?? '').toString();
      _pollOpened = u['email_poll_opened'] != false;
      _pollReminder = u['email_poll_reminder'] != false;
      _payerPicked = u['email_payer_picked'] != false;
      _billReminder = u['email_bill_reminder'] != false;
    }
  }

  @override
  void dispose() {
    _nameCtrl.dispose();
    _upiCtrl.dispose();
    super.dispose();
  }

  Future<void> _save() async {
    setState(() => _busy = true);
    try {
      final res = await ref.read(apiClientProvider).patch(
        '/api/v1/auth/profile/',
        data: {
          'display_name': _nameCtrl.text.trim(),
          'upi_id': _upiCtrl.text.trim(),
          'email_poll_opened': _pollOpened,
          'email_poll_reminder': _pollReminder,
          'email_payer_picked': _payerPicked,
          'email_bill_reminder': _billReminder,
        },
      );
      if (res is Map && res['user'] is Map) {
        ref.read(authProvider.notifier).updateUser(Map<String, dynamic>.from(res['user'] as Map));
      }
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('Profile saved')));
      }
    } on ApiException catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(e.detail)));
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _pickAvatar(ImageSource source) async {
    final picked = await ImagePicker().pickImage(source: source, maxWidth: 800);
    if (picked == null) return;
    setState(() => _busy = true);
    try {
      final res = await ref.read(apiClientProvider).uploadFile(
        '/api/v1/me/avatar/',
        field: 'image',
        filePath: picked.path,
      );
      final cur = Map<String, dynamic>.from(ref.read(authProvider).user ?? {});
      if (res is Map) {
        cur.addAll(Map<String, dynamic>.from(res));
        ref.read(authProvider.notifier).updateUser(cur);
      }
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('Photo updated')));
      }
    } on ApiException catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(e.detail)));
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _removeAvatar() async {
    setState(() => _busy = true);
    try {
      final res = await ref.read(apiClientProvider).delete('/api/v1/me/avatar/');
      final cur = Map<String, dynamic>.from(ref.read(authProvider).user ?? {});
      if (res is Map) {
        cur.addAll(Map<String, dynamic>.from(res));
        ref.read(authProvider.notifier).updateUser(cur);
      }
    } on ApiException catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(e.detail)));
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final auth = ref.watch(authProvider);
    final themeMode = ref.watch(themeModeProvider);
    return Scaffold(
      appBar: AppBar(title: const Text('Your profile')),
      body: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          Card(
            child: Padding(
              padding: const EdgeInsets.all(16),
              child: Column(
                children: [
                  Row(
                    children: [
                      ChaiAvatar(
                        name: auth.displayName,
                        imageUrl: auth.user?['avatar_url'] as String?,
                        radius: 36,
                      ),
                      const SizedBox(width: 16),
                      Expanded(
                        child: Wrap(
                          spacing: 8,
                          runSpacing: 8,
                          children: [
                            OutlinedButton.icon(
                              onPressed: _busy ? null : () => _pickAvatar(ImageSource.gallery),
                              icon: const Icon(Icons.photo_library_outlined, size: 18),
                              label: const Text('Gallery'),
                            ),
                            OutlinedButton.icon(
                              onPressed: _busy ? null : () => _pickAvatar(ImageSource.camera),
                              icon: const Icon(Icons.camera_alt_outlined, size: 18),
                              label: const Text('Camera'),
                            ),
                            if ((auth.user?['avatar_url'] ?? '').toString().isNotEmpty)
                              TextButton(
                                onPressed: _busy ? null : _removeAvatar,
                                child: const Text('Remove', style: TextStyle(color: ChaiColors.red)),
                              ),
                          ],
                        ),
                      ),
                    ],
                  ),
                  const SizedBox(height: 16),
                  TextField(
                    controller: _nameCtrl,
                    decoration: const InputDecoration(labelText: 'Display name'),
                  ),
                  const SizedBox(height: 12),
                  TextField(
                    controller: _upiCtrl,
                    decoration: const InputDecoration(
                      labelText: 'UPI ID (optional, shown only to your groups)',
                      hintText: 'name@okaxis',
                    ),
                  ),
                  const SizedBox(height: 12),
                  const Align(
                    alignment: Alignment.centerLeft,
                    child: Text('Email notifications', style: TextStyle(fontWeight: FontWeight.w700)),
                  ),
                  SwitchListTile(
                    contentPadding: EdgeInsets.zero,
                    title: const Text('Poll opened'),
                    value: _pollOpened,
                    onChanged: (v) => setState(() => _pollOpened = v),
                  ),
                  SwitchListTile(
                    contentPadding: EdgeInsets.zero,
                    title: const Text('Reminder before poll closes'),
                    value: _pollReminder,
                    onChanged: (v) => setState(() => _pollReminder = v),
                  ),
                  SwitchListTile(
                    contentPadding: EdgeInsets.zero,
                    title: const Text("You are picked as today's payer"),
                    value: _payerPicked,
                    onChanged: (v) => setState(() => _payerPicked = v),
                  ),
                  SwitchListTile(
                    contentPadding: EdgeInsets.zero,
                    title: const Text('Unpaid dues reminders'),
                    value: _billReminder,
                    onChanged: (v) => setState(() => _billReminder = v),
                  ),
                  const SizedBox(height: 12),
                  SizedBox(
                    width: double.infinity,
                    child: FilledButton(
                      onPressed: _busy ? null : _save,
                      child: Text(_busy ? 'Saving...' : 'Save profile'),
                    ),
                  ),
                ],
              ),
            ),
          ),
          const SizedBox(height: 12),
          Card(
            child: Padding(
              padding: const EdgeInsets.all(16),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  const Text('Theme', style: TextStyle(fontWeight: FontWeight.w700)),
                  const SizedBox(height: 10),
                  SegmentedButton<ThemeMode>(
                    segments: const [
                      ButtonSegment(value: ThemeMode.light, label: Text('Light'), icon: Icon(Icons.light_mode)),
                      ButtonSegment(value: ThemeMode.dark, label: Text('Dark'), icon: Icon(Icons.dark_mode)),
                      ButtonSegment(value: ThemeMode.system, label: Text('Auto'), icon: Icon(Icons.settings_brightness)),
                    ],
                    selected: {themeMode},
                    onSelectionChanged: (s) => ref.read(themeModeProvider.notifier).setMode(s.first),
                  ),
                ],
              ),
            ),
          ),
          const SizedBox(height: 12),
          OutlinedButton.icon(
            onPressed: () => ref.read(authProvider.notifier).logout(),
            icon: const Icon(Icons.logout, color: ChaiColors.red),
            label: const Text('Logout', style: TextStyle(color: ChaiColors.red)),
          ),
        ],
      ),
    );
  }
}
