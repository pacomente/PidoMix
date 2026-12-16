// Caja en formato tiendas: talle y color, cambios (lo que devuelve resta) y ticket de regalo sin precios.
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
import 'package:trappi_caja/ticket.dart';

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
  final local = Local.at(Directory.systemTemp.createTempSync('tiendas'));
  local.config = {
    'token': 'x',
    'me': {
      'store': {'id': 4, 'name': 'Moda Norte', 'address': 'Alsina 400'},
      'cashiers': [{'id': 1, 'name': 'Caro', 'is_owner': false}],
      'methods': [
        {'id': 'efectivo', 'label': 'Efectivo'},
        {'id': 'mercadopago', 'label': 'Mercado Pago'},
        {'id': 'transferencia', 'label': 'Transferencia'},
      ],
      'points_pay': {'enabled': false},
      'free_discount_pct': 10,
      'features': {'customers': true, 'stock': true},
      'format': 'tiendas',
      'bills': [20000, 10000, 2000, 1000, 500, 200, 100, 50, 20, 10],
      'delivery': {'enabled': false, 'zones': []},
    },
  };
  final talle = {'id': 1, 'name': 'Talle', 'required': true, 'min': 1, 'max': 1, 'options': [
    {'id': 11, 'name': 'M', 'price': 0}, {'id': 12, 'name': 'L', 'price': 0}, {'id': 13, 'name': 'XL', 'price': 0},
  ]};
  final color = {'id': 2, 'name': 'Color', 'required': true, 'min': 1, 'max': 1, 'options': [
    {'id': 21, 'name': 'Blanco', 'price': 0}, {'id': 22, 'name': 'Negro', 'price': 0}, {'id': 23, 'name': 'Violeta', 'price': 0},
  ]};
  local.catalog = {
    'sections': [{'id': 1, 'name': 'Remeras'}, {'id': 2, 'name': 'Pantalones'}, {'id': 3, 'name': 'Abrigos'}, {'id': 4, 'name': 'Accesorios'}],
    'products': [
      {'id': 1, 'name': 'Remera básica algodón', 'price': 14900, 'section_id': 1, 'groups': [talle, color], 'barcode': '7790012', 'stock': 7},
      {'id': 2, 'name': 'Jean recto', 'price': 39900, 'section_id': 2, 'groups': [talle]},
      {'id': 3, 'name': 'Buzo canguro', 'price': 29900, 'section_id': 3, 'groups': [talle, color]},
      {'id': 4, 'name': 'Zapatillas urbanas', 'price': 59900, 'section_id': 4, 'groups': []},
      {'id': 5, 'name': 'Gorra', 'price': 9900, 'section_id': 4, 'groups': []},
      {'id': 6, 'name': 'Medias x3', 'price': 5900, 'section_id': 4, 'groups': []},
    ],
    'favorites': [1, 2, 3, 4, 5],
    'promos': [],
    'tables': [],
  };
  return Caja(local)
    ..stage = Stage.sell
    ..cashier = {'id': 1, 'name': 'Caro', 'is_owner': false}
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

  test('cambio: lo devuelto resta, no entra en promos y viaja como return', () {
    final caja = _caja();
    caja.addProduct(caja.products[0], modifiers: [{'id': 11, 'name': 'M', 'price': 0}, {'id': 21, 'name': 'Blanco', 'price': 0}]);
    caja.addProduct(caja.products[2], modifiers: [{'id': 12, 'name': 'L', 'price': 0}, {'id': 22, 'name': 'Negro', 'price': 0}], back: true);
    expect(caja.cart.last.total, -29900);
    expect(caja.subtotal, 14900 - 29900);
    expect(caja.cart.last.toJson(), {'product_id': 3, 'quantity': 1, 'return': true, 'modifiers': [12, 22]});
    expect(caja.cart.last.preview()['name'], 'Cambio: devuelve Buzo canguro');
  });

  test('ticket de regalo: se arma sin precios', () async {
    final sale = {
      'total': 24900, 'subtotal': 24900, 'payment_method': 'efectivo', 'sold_at': '2026-12-16T15:00:00Z', 'number': 12,
      'lines': [
        {'name': 'Remera básica algodón', 'quantity': 1, 'total': 14900, 'modifiers_text': 'M, Blanco'},
        {'name': 'Jean recto', 'quantity': 1, 'total': 39900, 'modifiers_text': '42'},
        {'name': 'Cambio: devuelve Buzo canguro', 'quantity': 1, 'total': -29900},
      ],
    };
    final gift = await ticketPdf({'name': 'Moda Norte'}, sale, gift: true);
    expect(gift.bytes.length, greaterThan(500));
  });

  testWidgets('tiendas: talle y color, cambio y cobrar', (t) async {
    await t.runAsync(_fonts);
    t.view.physicalSize = const Size(1366, 800);
    t.view.devicePixelRatio = 1;
    addTearDown(t.view.reset);
    final caja = _caja();
    await t.pumpWidget(RepaintBoundary(key: shot, child: MaterialApp(theme: trappiTheme(), debugShowCheckedModeBanner: false, home: SellScreen(caja: caja))));
    await t.pump();
    expect(find.text('Cambio (F8)'), findsOneWidget);
    expect(find.textContaining('Nombre para llamarlo'), findsNothing);

    await t.tap(find.text('Remera básica algodón').first);
    await t.pumpAndSettle();
    expect(find.textContaining('Aclaración para la cocina'), findsNothing);
    await t.tap(find.widgetWithText(ChoiceChip, 'M'));
    await t.tap(find.widgetWithText(ChoiceChip, 'Blanco'));
    await t.pump();
    expect(find.text('Agregar M · Blanco (Enter)'), findsOneWidget);
    await save(t, 't1-talle');
    await t.tap(find.text('Agregar M · Blanco (Enter)'));
    await t.pumpAndSettle();
    caja.addProduct(caja.products[1], modifiers: [{'id': 12, 'name': 'L', 'price': 0}]);

    // cambio: devuelve un buzo L negro
    await t.tap(find.text('Cambio (F8)'));
    await t.pumpAndSettle();
    expect(find.text('Elegí lo que devuelve…'), findsOneWidget);
    await t.tap(find.text('Buzo canguro').first);
    await t.pumpAndSettle();
    expect(find.text('Devuelve: Buzo canguro'), findsOneWidget);
    await t.tap(find.widgetWithText(ChoiceChip, 'L'));
    await t.tap(find.widgetWithText(ChoiceChip, 'Negro'));
    await t.pump();
    await t.tap(find.text('Devuelve L · Negro (Enter)'));
    await t.pumpAndSettle();
    expect(caja.cart.last.back, isTrue);
    expect(find.text('↩ Devuelve: Buzo canguro'), findsOneWidget);
    expect(find.text('Cambio (F8)'), findsOneWidget); // el modo cambio se apaga solo
    expect(caja.total, 14900 + 39900 - 29900);
    await save(t, 't2-cambio');

    await t.sendKeyEvent(LogicalKeyboardKey.f2);
    await t.pumpAndSettle();
    expect(find.byType(ChargeDialog), findsOneWidget);
  });
}
