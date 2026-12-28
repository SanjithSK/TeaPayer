import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:qr_flutter/qr_flutter.dart';
import 'package:url_launcher/url_launcher.dart';
import '../core/api_client.dart';
import '../core/theme.dart';
import '../core/utils.dart';
import '../providers/app_providers.dart';
import '../widgets/common.dart';

class SplitScreen extends ConsumerStatefulWidget {
  final int billId;
  const SplitScreen({super.key, required this.billId});

  @override
  ConsumerState<SplitScreen> createState() => _SplitScreenState();
}

class _SplitScreenState extends ConsumerState<SplitScreen> {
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
      final res = await ref.read(apiClientProvider).get('/api/v1/bills/${widget.billId}/split/');
      if (res is Map) _data = Map<String, dynamic>.from(res);
    } on ApiException catch (e) {
      _error = e.detail;
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  Future<void> _lineAction(int lineId, String action, {Map<String, dynamic>? body}) async {
    try {
      await ref.read(apiClientProvider).post('/api/v1/bill-lines/$lineId/$action/', data: body);
      await _load();
    } on ApiException catch (e) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(e.detail)));
    }
  }

  Future<void> _markAllPaid() async {
    try {
      await ref.read(apiClientProvider).post('/api/v1/bills/${widget.billId}/mark-all-paid/');
      await _load();
    } on ApiException catch (e) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(e.detail)));
    }
  }

  String _extractUpiId(String upiUrl) {
    if (upiUrl.isEmpty) return '';
    try {
      final uri = Uri.parse(upiUrl);
      return uri.queryParameters['pa'] ?? '';
    } catch (_) {
      return '';
    }
  }

  @override
  Widget build(BuildContext context) {
    final bill = _data['bill'] is Map ? Map<String, dynamic>.from(_data['bill'] as Map) : <String, dynamic>{};
    final lines = (_data['lines'] as List? ?? []).map((e) => Map<String, dynamic>.from(e as Map)).toList();
    final isPayer = _data['is_payer'] == true;
    final isOwner = _data['is_owner'] == true || _data['is_admin'] == true;
    final upiUrl = (_data['upi_url'] ?? '').toString();
    final upiId = _extractUpiId(upiUrl);
    final myLine = lines.where((l) => l['is_me'] == true).isNotEmpty
        ? lines.firstWhere((l) => l['is_me'] == true)
        : null;
    final settled = (bill['settled_count'] as num?)?.toInt() ?? 0;
    final totalCount = (bill['total_count'] as num?)?.toInt() ?? lines.length;
    final progress = totalCount > 0 ? settled / totalCount : 0.0;

    return Scaffold(
      appBar: AppBar(title: const Text('Bill split')),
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
                          padding: const EdgeInsets.all(18),
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Row(
                                mainAxisAlignment: MainAxisAlignment.spaceBetween,
                                children: [
                                  Text(
                                    formatRs(bill['total_amount']),
                                    style: Theme.of(context).textTheme.headlineMedium?.copyWith(fontWeight: FontWeight.w900),
                                  ),
                                  Chip(
                                    label: Text(
                                      bill['all_settled'] == true ? '✓ All settled' : '$settled of $totalCount settled',
                                      style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 12),
                                    ),
                                  ),
                                ],
                              ),
                              Text('Paid by ${bill['payer_name'] ?? ''}'),
                              const SizedBox(height: 12),
                              ClipRRect(
                                borderRadius: BorderRadius.circular(999),
                                child: LinearProgressIndicator(
                                  value: progress,
                                  minHeight: 8,
                                  color: ChaiColors.green,
                                ),
                              ),
                            ],
                          ),
                        ),
                      ),
                      if (myLine != null && !isPayer && myLine['status'] != 'confirmed') ...[
                        const SizedBox(height: 12),
                        Card(
                          shape: RoundedRectangleBorder(
                            borderRadius: BorderRadius.circular(14),
                            side: const BorderSide(color: ChaiColors.chai, width: 2),
                          ),
                          child: Padding(
                            padding: const EdgeInsets.all(16),
                            child: Column(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              children: [
                                Text(
                                  myLine['status'] == 'requested'
                                      ? 'Waiting for ${bill['payer_name']} to confirm'
                                      : 'You owe ${bill['payer_name']} ${formatRs(myLine['amount'])}',
                                  style: const TextStyle(fontWeight: FontWeight.w800, fontSize: 17),
                                ),
                                const SizedBox(height: 4),
                                Text('${myLine['item_name']} × ${myLine['quantity']}'),
                                const SizedBox(height: 12),
                                if (myLine['status'] == 'pending') ...[
                                  Wrap(
                                    spacing: 8,
                                    runSpacing: 8,
                                    children: [
                                      if (upiUrl.isNotEmpty)
                                        FilledButton.icon(
                                          onPressed: () async {
                                            final messenger = ScaffoldMessenger.of(context);
                                            final launched = await launchUrl(
                                              Uri.parse(upiUrl),
                                              mode: LaunchMode.externalApplication,
                                            );
                                            if (!launched) {
                                              messenger.showSnackBar(
                                                const SnackBar(
                                                  content: Text('Could not open UPI app. Copy the UPI ID or scan the QR below.'),
                                                ),
                                              );
                                            }
                                          },
                                          icon: const Icon(Icons.account_balance_wallet_outlined, size: 18),
                                          label: const Text('Pay with UPI'),
                                        ),
                                      OutlinedButton(
                                        onPressed: () => _lineAction(myLine['id'] as int, 'request-paid', body: {'method': 'UPI'}),
                                        child: const Text("I've paid"),
                                      ),
                                    ],
                                  ),
                                  if (upiId.isNotEmpty) ...[
                                    const SizedBox(height: 10),
                                    InkWell(
                                      onTap: () {
                                        Clipboard.setData(ClipboardData(text: upiId));
                                        ScaffoldMessenger.of(context).showSnackBar(
                                          SnackBar(content: Text('Copied UPI ID: $upiId')),
                                        );
                                      },
                                      child: Row(
                                        mainAxisSize: MainAxisSize.min,
                                        children: [
                                          Text('UPI ID: $upiId', style: const TextStyle(fontWeight: FontWeight.w600, fontSize: 13)),
                                          const SizedBox(width: 6),
                                          const Icon(Icons.copy, size: 15),
                                        ],
                                      ),
                                    ),
                                  ],
                                  if (upiUrl.isNotEmpty) ...[
                                    const SizedBox(height: 14),
                                    Container(
                                      padding: const EdgeInsets.all(10),
                                      decoration: BoxDecoration(
                                        color: Colors.white,
                                        borderRadius: BorderRadius.circular(12),
                                        border: Border.all(color: ChaiColors.borderLight),
                                      ),
                                      child: QrImageView(
                                        data: upiUrl,
                                        size: 168,
                                        backgroundColor: Colors.white,
                                      ),
                                    ),
                                  ],
                                ] else
                                  TextButton(
                                    onPressed: () => _lineAction(myLine['id'] as int, 'cancel-request'),
                                    child: const Text('Cancel request'),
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
                            children: [
                              Padding(
                                padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 8),
                                child: Row(
                                  mainAxisAlignment: MainAxisAlignment.spaceBetween,
                                  children: [
                                    const Text('Participants', style: TextStyle(fontWeight: FontWeight.w800)),
                                    if ((isPayer || isOwner) && bill['all_settled'] != true)
                                      TextButton(
                                        onPressed: _markAllPaid,
                                        child: const Text('Mark all received'),
                                      ),
                                  ],
                                ),
                              ),
                              ...lines.map((ln) {
                                final st = (ln['status'] ?? 'pending').toString();
                                return ListTile(
                                  leading: ChaiAvatar(
                                    name: (ln['member_name'] ?? '?').toString(),
                                    imageUrl: ln['avatar_url'] as String?,
                                    radius: 18,
                                  ),
                                  title: Text(
                                    (ln['member_name'] ?? '').toString(),
                                    style: const TextStyle(fontWeight: FontWeight.w700),
                                  ),
                                  subtitle: Text('${ln['item_name']} × ${ln['quantity']} · ${formatRs(ln['amount'])}'),
                                  trailing: st == 'confirmed'
                                      ? const Chip(
                                          label: Text('✓ Paid', style: TextStyle(color: ChaiColors.green, fontWeight: FontWeight.w700, fontSize: 11)),
                                        )
                                      : ((isPayer || isOwner) && ln['is_payer'] != true
                                          ? Row(
                                              mainAxisSize: MainAxisSize.min,
                                              children: [
                                                if (st == 'requested')
                                                  IconButton(
                                                    tooltip: 'Not received',
                                                    icon: const Icon(Icons.close, color: ChaiColors.red),
                                                    onPressed: () => _lineAction(ln['id'] as int, 'not-received'),
                                                  ),
                                                FilledButton(
                                                  style: FilledButton.styleFrom(
                                                    backgroundColor: ChaiColors.green,
                                                    foregroundColor: Colors.white,
                                                    minimumSize: const Size(0, 34),
                                                    padding: const EdgeInsets.symmetric(horizontal: 10),
                                                  ),
                                                  onPressed: () => _lineAction(
                                                    ln['id'] as int,
                                                    st == 'requested' ? 'confirm' : 'mark-paid',
                                                  ),
                                                  child: Text(st == 'requested' ? 'Confirm' : 'Mark paid', style: const TextStyle(fontSize: 12)),
                                                ),
                                              ],
                                            )
                                          : Chip(
                                              label: Text(
                                                st == 'requested' ? 'Says paid' : 'Pending',
                                                style: const TextStyle(fontSize: 11, fontWeight: FontWeight.w700),
                                              ),
                                            )),
                                );
                              }),
                            ],
                          ),
                        ),
                      ),
                    ],
                  ),
                ),
    );
  }
}
