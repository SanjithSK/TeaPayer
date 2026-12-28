import 'package:flutter_test/flutter_test.dart';
import 'package:chairound/core/utils.dart';

void main() {
  test('formatRs formats whole and decimal rupee amounts cleanly', () {
    expect(formatRs('25.00'), 'Rs.25');
    expect(formatRs('25.50'), 'Rs.25.50');
    expect(formatRs(0), 'Rs.0');
  });
}
