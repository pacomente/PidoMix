// Caja en formato supermercado (el Market): escanear, multiplicar, pesar, etiquetas de balanza y avisos de stock.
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
  final local = Local.at(Directory.systemTemp.createTempSync('super'));
  local.config = {
    'token': 'x',
    'me': {
      'store': {'id': 2, 'name': 'Trappi Market', 'address': 'Alsina 200'},
      'cashiers': [{'id': 1, 'name': 'Sofi', 'is_owner': false}],
      'methods': [
        {'id': 'efectivo', 'label': 'Efectivo'},
        {'id': 'mercadopago', 'label': 'Mercado Pago'},
        {'id': 'transferencia', 'label': 'Transferencia'},
      ],
      'points_pay': {'enabled': false},
      'free_discount_pct': 10,
      'features': {'promos': true, 'stock': true, 'report': true},
      'format': 'super',
      'bills': [20000, 10000, 2000, 1000, 500, 200, 100, 50, 20, 10],
      'delivery': {'enabled': false, 'zones': []},
    },
  };
  local.catalog = {
    'sections': [{'id': 1, 'name': 'Almacén'}, {'id': 2, 'name': 'Bebidas'}, {'id': 3, 'name': 'Frescos'}],
    'products': [
      {'id': 1, 'name': 'Leche entera 1 L', 'price': 1450, 'section_id': 3, 'groups': [], 'barcode': '7790001000011', 'stock': 5},
      {'id': 2, 'name': 'Fideos tirabuzón 500 g', 'price': 1200, 'section_id': 1, 'groups': [], 'barcode': '7790001000028'},
      {'id': 3, 'name': 'Queso de máquina', 'price': 12900, 'section_id': 3, 'groups': [], 'barcode': '123', 'by_weight': true, 'step': 50},
      {'id': 4, 'name': 'Gaseosa cola 2,25 L', 'price': 3200, 'section_id': 2, 'groups': [], 'barcode': '7790001000042'},
      {'id': 5, 'name': 'Banana', 'price': 2400, 'section_id': 3, 'groups': [], 'by_weight': true, 'step': 50},
      {'id': 6, 'name': 'Yogur bebible frutilla 900 g', 'price': 1750, 'section_id': 3, 'groups': [], 'barcode': '7790001000066'},
      {'id': 7, 'name': 'Pan francés', 'price': 3000, 'section_id': 1, 'groups': [], 'by_weight': true, 'step': 50},
      {'id': 8, 'name': 'Hielo 2 kg', 'price': 1500, 'section_id': 2, 'groups': []},
      {'id': 9, 'name': 'Bolsa', 'price': 100, 'section_id': 1, 'groups': []},
    ],
    'favorites': [4, 1, 8, 9],
    'promos': [
      {'id': 1, 'name': '2x1 en gaseosas', 'kind': 'nxm', 'buy': 2, 'pay': 1, 'value': 0, 'product_ids': [4], 'section_ids': [], 'days': '0123456', 'start': null, 'end': null},
    ],
    'tables': [],
  };
  return Caja(local)
    ..stage = Stage.sell
    ..cashier = {'id': 1, 'name': 'Sofi', 'is_owner': false}
    ..shift = {'shift_id': 1, 'sales': 0, 'total': 0, 'opening_cash': 20000, 'expected_cash': 20000, 'by_method': {}, 'movements': []};
}

Future<void> _type(WidgetTester t, String text) async {
  for (final ch in text.split('')) {
    final key = switch (ch) {
      '*' => LogicalKeyboardKey.numpadMultiply,
      ',' => LogicalKeyboardKey.comma,
      _ => LogicalKeyboardKey(LogicalKeyboardKey.digit0.keyId + int.parse(ch)),
    };
    await t.sendKeyEvent(key, character: ch);
  }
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

  test('peso: etiqueta de la balanza, kilos y gramos', () {
    final caja = _caja();
    final hit = caja.scan('2000123003507'); // 20 + 00123 (el código del queso) + 00350 g + verificador
    expect(hit!.$1['id'], 3);
    expect(hit.$2, 350);
    expect(caja.scan('7790001000011')!.$1['id'], 1);
    expect(caja.scan('2000999003507'), isNull);
    caja.addProduct(hit.$1, grams: hit.$2);
    expect(caja.cart.single.total, 4515);
    expect(caja.cart.single.toJson(), {'product_id': 3, 'quantity': 1, 'grams': 350});
    expect(caja.cart.single.preview()['name'], 'Queso de máquina · 350 g');
    caja.addProduct(hit.$1, grams: 200); // otra pesada: otra línea
    expect(caja.cart.length, 2);
    expect(weightLabel(1250), '1,25 kg');
    expect(weightLabel(1000), '1 kg');
  });

  testWidgets('supermercado: escanear, 3 ×, pesar y cobrar', (t) async {
    await t.runAsync(_fonts);
    t.view.physicalSize = const Size(1366, 800);
    t.view.devicePixelRatio = 1;
    addTearDown(t.view.reset);
    final caja = _caja();
    await t.pumpWidget(RepaintBoundary(key: shot, child: MaterialApp(theme: trappiTheme(), debugShowCheckedModeBanner: false, home: SellScreen(caja: caja))));
    await t.pump();
    expect(find.text('Escaneá el producto o escribí el nombre…'), findsOneWidget);
    expect(find.text('Pasá el primer producto por el lector'), findsOneWidget);
    await save(t, 's0-vacia');

    // el lector "tipea" el código y Enter
    await _type(t, '7790001000011');
    await t.sendKeyEvent(LogicalKeyboardKey.enter);
    await t.pumpAndSettle();
    expect(caja.cart.single.name, 'Leche entera 1 L');
    // 2 × y la leche otra vez: quedan 2 en stock
    await _type(t, '2*');
    await t.pump();
    expect(find.text('2 ×'), findsOneWidget);
    await _type(t, '7790001000011');
    await t.sendKeyEvent(LogicalKeyboardKey.enter);
    await t.pumpAndSettle();
    expect(caja.cart.single.quantity, 3);
    expect(find.textContaining('quedan 2'), findsWidgets);
    // fideos y dos gaseosas (2x1)
    caja.addProduct(caja.products.firstWhere((p) => p['id'] == 2));
    caja.addProduct(caja.products.firstWhere((p) => p['id'] == 4), quantity: 2);
    // etiqueta de la balanza: entra con el peso
    await _type(t, '2000123003507');
    await t.sendKeyEvent(LogicalKeyboardKey.enter);
    await t.pumpAndSettle();
    expect(caja.cart.last.grams, 350);
    // banana sin etiqueta: se toca y se escribe el peso
    await t.tap(find.text('Banana'));
    await t.pumpAndSettle();
    expect(find.text('Pesar: Banana'), findsOneWidget);
    await t.enterText(find.byType(TextField).last, '1,2');
    await t.pump();
    expect(find.text('1,2 kg = \$ 2.880'), findsOneWidget);
    await save(t, 's1-pesar');
    await t.tap(find.text('Agregar'));
    await t.pumpAndSettle();
    expect(caja.cart.last.grams, 1200);
    // 3 × con el teclado en pantalla y el yogur
    await t.tap(find.byKey(const ValueKey('tecla-3')));
    await t.tap(find.byKey(const ValueKey('tecla-×')));
    await t.pump();
    await _type(t, '7790001000066');
    await t.sendKeyEvent(LogicalKeyboardKey.enter);
    await t.pumpAndSettle();
    expect(caja.cart.last.quantity, 3);
    expect(caja.total, 1450 * 3 + 1200 + 3200 * 2 - 3200 + 4515 + 2880 + 1750 * 3);
    await save(t, 's2-ticket');

    // código desconocido: avisa y no agrega nada
    final n = caja.cart.length;
    await _type(t, '999');
    await t.sendKeyEvent(LogicalKeyboardKey.enter);
    await t.pumpAndSettle();
    expect(caja.cart.length, n);

    // cobrar (F2): la misma ventana de siempre
    await t.sendKeyEvent(LogicalKeyboardKey.f2);
    await t.pumpAndSettle();
    expect(find.byType(ChargeDialog), findsOneWidget);
    await save(t, 's3-cobrar');
  });
}
