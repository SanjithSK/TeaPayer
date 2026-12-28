import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import '../core/api_client.dart';
import '../core/theme.dart';
import '../core/utils.dart';
import '../providers/app_providers.dart';
import '../widgets/common.dart';

class DuesScreen extends ConsumerStatefulWidget {
  final String code;
  const DuesScreen({super.key, required this.code});

  @override
  ConsumerState<DuesScreen> createState() => _DuesScreenState();
}

class _DuesScreenState extends ConsumerState<DuesScreen> {
  bool _loading = true;
  String? _error;
  Map<String, dynamic> _data = {};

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
      final res = await ref.read(apiClientProvider).get('/api/v1/groups/${widget.code}/dues/');
      if (res is Map) _data = Map<String, dynamic>.from(res);
    } on ApiException catch (e) {
      _error = e.detail;
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final iOwe = (_data['i_owe'] as List? ?? []).map((e) => Map<String, dynamic>.from(e as Map)).toList();
    final owedToMe = (_data['owed_to_me'] as List? ?? []).map((e) => Map<String, dynamic>.from(e as Map)).toList();

    return Scaffold(
      appBar: AppBar(title: const Text('Dues ledger')),
      body: _loading
          ? const LoadingSkeleton()
          : _error != null
              ? ErrorState(message: _error!, onRetry: _load)
              : RefreshIndicator(
                  onRefresh: _load,
                  child: ListView(
                    padding: const EdgeInsets.all(16),
                    children: [
                      Card(
                        child: Padding(
                          padding: const EdgeInsets.all(16),
                          child: Row(
                            children: [
                              Expanded(
                                child: Column(
                                  crossAxisAlignment: CrossAxisAlignment.start,
                                  children: [
                                    const Text('You owe', style: TextStyle(fontSize: 12)),
                                    Text(
                                      formatRs(_data['total_i_owe']),
                                      style: const TextStyle(fontSize: 22, fontWeight: FontWeight.w900, color: ChaiColors.red),
                                    ),
                                  ],
                                ),
                              ),
                              Expanded(
                                child: Column(
                                  crossAxisAlignment: CrossAxisAlignment.start,
                                  children: [
                                    const Text('Owed to you', style: TextStyle(fontSize: 12)),
                                    Text(
                                      formatRs(_data['total_owed_to_me']),
                                      style: const TextStyle(fontSize: 22, fontWeight: FontWeight.w900, color: ChaiColors.green),
                                    ),
                                  ],
                                ),
                              ),
                            ],
                          ),
                        ),
                      ),
                      const SizedBox(height: 16),
                      const Text('Unpaid bills you owe', style: TextStyle(fontWeight: FontWeight.w800, fontSize: 15)),
                      const SizedBox(height: 8),
                      if (iOwe.isEmpty)
                        const Card(child: Padding(padding: EdgeInsets.all(16), child: Text('All settled! You owe nothing.')))
                      else
                        ...iOwe.map((row) => Padding(
                              padding: const EdgeInsets.only(bottom: 8),
                              child: Card(
                                child: ListTile(
                                  title: Text('${row['title'] ?? 'Bill'} · ${row['payer_name'] ?? ''}', style: const TextStyle(fontWeight: FontWeight.w700)),
                                  subtitle: Text(row['status']?.toString() ?? 'pending'),
                                  trailing: Text(formatRs(row['amount']), style: const TextStyle(color: ChaiColors.red, fontWeight: FontWeight.w800)),
                                  onTap: row['bill_id'] != null
                                      ? () => context.push('/bills/${row['bill_id']}/split').then((_) => _load())
                                      : null,
                                ),
                              ),
                            )),
                      if (owedToMe.isNotEmpty) ...[
                        const SizedBox(height: 16),
                        const Text('Owed to you', style: TextStyle(fontWeight: FontWeight.w800, fontSize: 15)),
                        const SizedBox(height: 8),
                        ...owedToMe.map((row) => Padding(
                              padding: const EdgeInsets.only(bottom: 8),
                              child: Card(
                                child: ListTile(
                                  title: Text((row['member_name'] ?? '').toString(), style: const TextStyle(fontWeight: FontWeight.w700)),
                                  subtitle: Text((row['title'] ?? '').toString()),
                                  trailing: Text(formatRs(row['amount']), style: const TextStyle(color: ChaiColors.green, fontWeight: FontWeight.w800)),
                                  onTap: row['bill_id'] != null
                                      ? () => context.push('/bills/${row['bill_id']}/split').then((_) => _load())
                                      : null,
                                ),
                              ),
                            )),
                      ],
                    ],
                  ),
                ),
    );
  }
}

class TurnsScreen extends ConsumerStatefulWidget {
  final String code;
  const TurnsScreen({super.key, required this.code});

  @override
  ConsumerState<TurnsScreen> createState() => _TurnsScreenState();
}

class _TurnsScreenState extends ConsumerState<TurnsScreen> {
  bool _loading = true;
  String? _error;
  Map<String, dynamic> _data = {};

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
      final res = await ref.read(apiClientProvider).get('/api/v1/groups/${widget.code}/fairness/');
      if (res is Map) _data = Map<String, dynamic>.from(res);
    } on ApiException catch (e) {
      _error = e.detail;
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  Future<void> _markOffline(int memberId, bool alreadyOffline) async {
    try {
      await ref.read(apiClientProvider).post(
        '/api/v1/groups/${widget.code}/fairness/',
        data: {
          'action': alreadyOffline ? 'unmark_paid_offline' : 'mark_paid_offline',
          'member_id': memberId,
        },
      );
      await _load();
    } on ApiException catch (e) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(e.detail)));
    }
  }

  @override
  Widget build(BuildContext context) {
    final isAdmin = _data['is_admin'] == true || _data['is_owner'] == true;
    final rows = (_data['rows'] as List? ?? _data['members'] as List? ?? [])
        .map((e) => Map<String, dynamic>.from(e as Map))
        .toList();

    return Scaffold(
      appBar: AppBar(title: const Text('Turn order')),
      body: _loading
          ? const LoadingSkeleton()
          : _error != null
              ? ErrorState(message: _error!, onRetry: _load)
              : RefreshIndicator(
                  onRefresh: _load,
                  child: ListView(
                    padding: const EdgeInsets.all(16),
                    children: [
                      if (_data['cycle_number'] != null)
                        Padding(
                          padding: const EdgeInsets.only(bottom: 12),
                          child: Text(
                            'Round #${_data['cycle_number']}',
                            style: Theme.of(context).textTheme.titleMedium?.copyWith(fontWeight: FontWeight.w800),
                          ),
                        ),
                      ...rows.map((r) {
                        final paid = r['has_paid'] == true || r['paid'] == true;
                        final offline = r['paid_offline'] == true;
                        return Padding(
                          padding: const EdgeInsets.only(bottom: 8),
                          child: Card(
                            child: ListTile(
                              leading: ChaiAvatar(name: (r['name'] ?? '?').toString(), imageUrl: r['avatar_url'] as String?, radius: 18),
                              title: Text((r['name'] ?? '').toString(), style: const TextStyle(fontWeight: FontWeight.w700)),
                              subtitle: Text(offline ? 'Paid offline' : (paid ? 'Paid this round' : 'Up next in rotation')),
                              trailing: isAdmin && r['member_id'] != null
                                  ? TextButton(
                                      onPressed: () => _markOffline(r['member_id'] as int, offline),
                                      child: Text(offline ? 'Undo' : 'Paid offline'),
                                    )
                                  : Icon(
                                      paid ? Icons.check_circle : Icons.schedule,
                                      color: paid ? ChaiColors.green : ChaiColors.orange,
                                    ),
                            ),
                          ),
                        );
                      }),
                    ],
                  ),
                ),
    );
  }
}

class HistoryScreen extends ConsumerStatefulWidget {
  final String code;
  const HistoryScreen({super.key, required this.code});

  @override
  ConsumerState<HistoryScreen> createState() => _HistoryScreenState();
}

class _HistoryScreenState extends ConsumerState<HistoryScreen> {
  bool _loading = true;
  String? _error;
  List<Map<String, dynamic>> _bills = [];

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
      final res = await ref.read(apiClientProvider).get('/api/v1/groups/${widget.code}/history/');
      if (res is Map) {
        _bills = (res['bills'] as List? ?? res['results'] as List? ?? [])
            .map((e) => Map<String, dynamic>.from(e as Map))
            .toList();
      }
    } on ApiException catch (e) {
      _error = e.detail;
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('Bill history')),
      body: _loading
          ? const LoadingSkeleton()
          : _error != null
              ? ErrorState(message: _error!, onRetry: _load)
              : _bills.isEmpty
                  ? const EmptyState(
                      icon: Icons.receipt_long_rounded,
                      title: 'No past bills yet',
                      message: 'Closed polls with orders will appear here.',
                    )
                  : RefreshIndicator(
                      onRefresh: _load,
                      child: ListView.separated(
                        padding: const EdgeInsets.all(16),
                        itemCount: _bills.length,
                        separatorBuilder: (_, __) => const SizedBox(height: 8),
                        itemBuilder: (_, i) {
                          final b = _bills[i];
                          return Card(
                            child: ListTile(
                              title: Text((b['title'] ?? b['poll_title'] ?? 'Bill').toString(), style: const TextStyle(fontWeight: FontWeight.w700)),
                              subtitle: Text('Payer: ${b['payer_name'] ?? ''} · ${b['date'] ?? ''}'),
                              trailing: Text(formatRs(b['total_amount']), style: const TextStyle(fontWeight: FontWeight.w800)),
                              onTap: () => context.push('/bills/${b['id']}/split'),
                            ),
                          );
                        },
                      ),
                    ),
    );
  }
}

class MenuScreen extends ConsumerStatefulWidget {
  final String code;
  const MenuScreen({super.key, required this.code});

  @override
  ConsumerState<MenuScreen> createState() => _MenuScreenState();
}

class _MenuScreenState extends ConsumerState<MenuScreen> {
  bool _loading = true;
  String? _error;
  bool _isAdmin = false;
  List<Map<String, dynamic>> _shops = [];
  List<Map<String, dynamic>> _items = [];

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
      final res = await ref.read(apiClientProvider).get('/api/v1/groups/${widget.code}/menu/');
      if (res is Map) {
        _isAdmin = res['is_admin'] == true || res['is_owner'] == true;
        _shops = (res['shops'] as List? ?? []).map((e) => Map<String, dynamic>.from(e as Map)).toList();
        _items = (res['items'] as List? ?? []).map((e) => Map<String, dynamic>.from(e as Map)).toList();
      }
    } on ApiException catch (e) {
      _error = e.detail;
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  Future<void> _addProductDialog() async {
    if (_shops.isEmpty) {
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('Add a shop first.')));
      return;
    }
    final nameCtrl = TextEditingController();
    final priceCtrl = TextEditingController();
    String category = 'tea';
    int shopId = _shops.first['id'] as int;
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setS) => AlertDialog(
          title: const Text('Add product'),
          content: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              TextField(controller: nameCtrl, decoration: const InputDecoration(labelText: 'Name')),
              const SizedBox(height: 8),
              TextField(
                controller: priceCtrl,
                keyboardType: const TextInputType.numberWithOptions(decimal: true),
                decoration: const InputDecoration(labelText: 'Price (Rs.)'),
              ),
              const SizedBox(height: 8),
              DropdownButtonFormField<String>(
                initialValue: category,
                decoration: const InputDecoration(labelText: 'Category'),
                items: const [
                  DropdownMenuItem(value: 'tea', child: Text('Tea')),
                  DropdownMenuItem(value: 'coffee', child: Text('Coffee')),
                  DropdownMenuItem(value: 'beverage', child: Text('Beverage')),
                  DropdownMenuItem(value: 'snacks', child: Text('Snacks')),
                  DropdownMenuItem(value: 'other', child: Text('Other')),
                ],
                onChanged: (v) => setS(() => category = v ?? 'tea'),
              ),
              const SizedBox(height: 8),
              DropdownButtonFormField<int>(
                initialValue: shopId,
                decoration: const InputDecoration(labelText: 'Shop'),
                items: _shops
                    .map((s) => DropdownMenuItem(value: s['id'] as int, child: Text((s['name'] ?? '').toString())))
                    .toList(),
                onChanged: (v) => setS(() => shopId = v ?? shopId),
              ),
            ],
          ),
          actions: [
            TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
            FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Add')),
          ],
        ),
      ),
    );
    if (ok != true) return;
    try {
      await ref.read(apiClientProvider).post(
        '/api/v1/groups/${widget.code}/menu/',
        data: {
          'action': 'create_item',
          'shop_id': shopId,
          'name': nameCtrl.text.trim(),
          'price': priceCtrl.text.trim(),
          'category': category,
        },
      );
      await _load();
    } on ApiException catch (e) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(e.detail)));
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('Menu')),
      floatingActionButton: _isAdmin
          ? FloatingActionButton.extended(
              onPressed: _addProductDialog,
              backgroundColor: ChaiColors.orange,
              foregroundColor: ChaiColors.textLight,
              icon: const Icon(Icons.add),
              label: const Text('Product'),
            )
          : null,
      body: _loading
          ? const LoadingSkeleton()
          : _error != null
              ? ErrorState(message: _error!, onRetry: _load)
              : RefreshIndicator(
                  onRefresh: _load,
                  child: ListView(
                    padding: const EdgeInsets.fromLTRB(16, 16, 16, 90),
                    children: [
                      const Text('Shops', style: TextStyle(fontWeight: FontWeight.w800, fontSize: 15)),
                      const SizedBox(height: 8),
                      ..._shops.map((s) => Padding(
                            padding: const EdgeInsets.only(bottom: 8),
                            child: Card(
                              child: ListTile(
                                title: Text((s['name'] ?? '').toString(), style: const TextStyle(fontWeight: FontWeight.w700)),
                                subtitle: Text(s['is_common'] == true ? 'Common catalog' : 'Our group'),
                                trailing: Chip(
                                  label: Text(
                                    s['is_included'] == true ? 'In polls' : 'Hidden',
                                    style: const TextStyle(fontSize: 11, fontWeight: FontWeight.w700),
                                  ),
                                ),
                              ),
                            ),
                          )),
                      const SizedBox(height: 16),
                      const Text('Products', style: TextStyle(fontWeight: FontWeight.w800, fontSize: 15)),
                      const SizedBox(height: 8),
                      ..._items.map((it) => Padding(
                            padding: const EdgeInsets.only(bottom: 8),
                            child: Card(
                              child: ListTile(
                                title: Text((it['name'] ?? '').toString(), style: const TextStyle(fontWeight: FontWeight.w700)),
                                subtitle: Text('${it['shop_name'] ?? ''} · ${it['category'] ?? ''}'),
                                trailing: Text(formatRs(it['effective_price'] ?? it['price']), style: const TextStyle(fontWeight: FontWeight.w800)),
                              ),
                            ),
                          )),
                    ],
                  ),
                ),
    );
  }
}
