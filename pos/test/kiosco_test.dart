// Caja en formato kiosco: los más vendidos en botones grandes (teclas 1 a 0) y cobro en dos toques.
// Con PREVIEW_OUT=carpeta guarda las imágenes.
import 'dart:io';
import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:trappi_caja/caja.dart';
import 'package:trappi_caja/local.dart';
import 'package:trappi_caja/screens.dart';
import 'package:trappi_caja/theme.dart';

Future<void> _fonts() async {
  const dir = '/opt/flutter/bin/cache/artifacts/material_fonts';
  if (!Directory(dir).existsSync() || Platform.environment['PREVIEW_TEST_FONT'] != null) return;
  for (final family in ['Segoe UI', 'Roboto']) {
    final f = FontLoader(family);
    for (final n in ['Roboto-Regular', 'Roboto-Medium', 'Roboto-Bold', 'Roboto-Black']) {
      f.addFont(File('$dir/$n.ttf').readAsBytes().then((b) => ByteData.view(b.buffer)));
    }
    await f.load();
  }
  final icons = FontLoader('MaterialIcons')..addFont(File('$dir/MaterialIcons-Regular.otf').readAsBytes().then((b) => ByteData.view(b.buffer)));
  await icons.load();
}

Caja _caja() {
  final local = Local.at(Directory.systemTemp.createTempSync('kiosco'));
  local.config = {
    'token': 'x',
    'me': {
      'store': {'id': 3, 'name': 'Kiosco El Puente', 'address': 'Alsina 300'},
      'cashiers': [{'id': 1, 'name': 'Mati', 'is_owner': false}],
      'methods': [
        {'id': 'efectivo', 'label': 'Efectivo'},
        {'id': 'mercadopago', 'label': 'Mercado Pago'},
        {'id': 'transferencia', 'label': 'Transferencia'},
      ],
      'points_pay': {'enabled': false},
      'free_discount_pct': 10,
      'features': {'stock': true},
      'format': 'kiosco',
      'bills': [20000, 10000, 2000, 1000, 500, 200, 100, 50, 20, 10],
      'delivery': {'enabled': false, 'zones': []},
    },
  };
  final names = ['Gaseosa 500 ml', 'Agua 500 ml', 'Alfajor triple', 'Caramelos x 10', 'Jugo en caja', 'Galletitas dulces', 'Chupetín', 'Energizante', 'Maní salado', 'Hielo 2 kg', 'Chicles', 'Turrón', 'Papas fritas chicas'];
  final prices = [1400, 900, 1100, 500, 800, 1300, 300, 2200, 900, 1500, 400, 350, 1200];
  local.catalog = {
    'sections': [{'id': 1, 'name': 'Golosinas'}, {'id': 2, 'name': 'Bebidas'}],
    'products': [
      for (var i = 0; i < names.length; i++)
        {'id': i + 1, 'name': names[i], 'price': prices[i], 'section_id': i.isEven ? 1 : 2, 'groups': [], if (i == 1) 'barcode': '7790002000017'},
    ],
    'favorites': [1, 2, 3, 4, 5, 6, 7, 8],
    'promos': [],
    'tables': [],
  };
  return Caja(local)
    ..stage = Stage.sell
    ..cashier = {'id': 1, 'name': 'Mati', 'is_owner': false}
    ..shift = {'shift_id': 1, 'sales': 0, 'total': 0, 'opening_cash': 10000, 'expected_cash': 10000, 'by_method': {}, 'movements': []};
}

void main() {
  final out = Platform.environment['PREVIEW_OUT'];
  final shot = GlobalKey();

  Future<void> save(WidgetTester t, String name) async {
    await t.pumpAndSettle();
    if (out == null) return;
    await t.runAsync(() async {
      final b = shot.currentContext!.findRenderObject()! as RenderRepaintBoundary;
      final img = await b.toImage(pixelRatio: 1);
      final png = await img.toByteData(format: ui.ImageByteFormat.png);
      File('$out/$name.png').writeAsBytesSync(png!.buffer.asUint8List());
    });
  }

  test('teclas rápidas del kiosco: los más vendidos y después el resto, del 1 al 0', () {
    final caja = _caja();
    expect(caja.isKiosk, isTrue);
    expect(caja.quick.length, 10);
    expect(caja.quick[8]['name'], 'Maní salado'); // después de los 8 más vendidos sigue el catálogo
    expect(caja.kioskGrid.length, 12);
  });

  testWidgets('kiosco: tocar, teclas 1 a 0, sacar uno y cobrar en dos toques', (t) async {
    await t.runAsync(_fonts);
    t.view.physicalSize = const Size(1366, 800);
    t.view.devicePixelRatio = 1;
    addTearDown(t.view.reset);
    final caja = _caja();
    await t.pumpWidget(RepaintBoundary(key: shot, child: MaterialApp(theme: trappiTheme(), debugShowCheckedModeBanner: false, home: SellScreen(caja: caja))));
    await t.pump();
    expect(find.text('carga, recarga, varios'), findsOneWidget);
    await save(t, 'k0-vacio');

    await t.tap(find.text('Gaseosa 500 ml'));
    await t.tap(find.text('Gaseosa 500 ml'));
    await t.pump();
    await t.sendKeyEvent(LogicalKeyboardKey.digit3, character: '3'); // alfajor
    await t.pump(const Duration(milliseconds: 200));
    await t.sendKeyEvent(LogicalKeyboardKey.digit0, character: '0'); // el décimo: hielo
    await t.pump(const Duration(milliseconds: 200));
    expect(caja.cart.map((l) => (l.name, l.quantity)).toList(), [('Gaseosa 500 ml', 2), ('Alfajor triple', 1), ('Hielo 2 kg', 1)]);
    // el número del botón saca uno
    await t.tap(find.byKey(const ValueKey('menos-10')));
    await t.pumpAndSettle();
    expect(caja.cart.length, 2);
    expect(find.text('2'), findsWidgets);
    expect(caja.total, 1400 * 2 + 1100);
    await save(t, 'k1-venta');

    // Enter sin nada escrito: efectivo justo, sin la ventana de cobro
    await t.sendKeyEvent(LogicalKeyboardKey.enter);
    for (var i = 0; i < 10 && caja.cart.isNotEmpty; i++) {  // guarda la venta en la compu: con tiempo real
      await t.runAsync(() => Future.delayed(const Duration(milliseconds: 100)));
      await t.pump();
    }
    await t.pumpAndSettle();
    expect(caja.cart, isEmpty);
    expect(caja.lastSale!['payment_method'], 'efectivo');
    expect(caja.lastSale!['total'], 3900);
    expect(caja.local.pending.single['items'], [
      {'product_id': 1, 'quantity': 2},
      {'product_id': 3, 'quantity': 1},
    ]);
    await save(t, 'k2-cobrado');
  });
}
