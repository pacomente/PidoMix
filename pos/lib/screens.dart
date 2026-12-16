import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:printing/printing.dart';
import 'package:qr_flutter/qr_flutter.dart';
import 'package:window_manager/window_manager.dart';

import 'api.dart';
import 'caja.dart';
import 'theme.dart';
import 'ticket.dart';

// ---------------------------------------------------------------- comunes

void toast(BuildContext context, String text, {bool error = false}) {
  ScaffoldMessenger.of(context)
    ..hideCurrentSnackBar()
    ..showSnackBar(SnackBar(
      content: Text(text, style: const TextStyle(fontSize: 15)),
      backgroundColor: error ? red : dark,
      behavior: SnackBarBehavior.floating,
      width: 520,
      duration: Duration(seconds: error ? 5 : 2),
    ));
}

Widget logo({double size = 22, bool onDark = true}) => Row(mainAxisSize: MainAxisSize.min, children: [
      Container(
        width: size * 1.5,
        height: size * 1.5,
        alignment: Alignment.center,
        decoration: BoxDecoration(color: violet, borderRadius: BorderRadius.circular(size * .4)),
        child: Text('T', style: TextStyle(color: Colors.white, fontWeight: FontWeight.w900, fontSize: size)),
      ),
      SizedBox(width: size * .45),
      Text('Trappi Caja', style: TextStyle(fontWeight: FontWeight.w800, fontSize: size, color: onDark ? Colors.white : ink)),
    ]);

class Kbd extends StatelessWidget {
  const Kbd(this.text, {super.key, this.light = false});
  final String text;
  final bool light;
  @override
  Widget build(BuildContext context) => Container(
        padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
        decoration: BoxDecoration(
          color: light ? Colors.white24 : violetSoft,
          borderRadius: BorderRadius.circular(6),
          border: Border.all(color: light ? Colors.white38 : line),
        ),
        child: Text(text, style: TextStyle(fontSize: 12, fontWeight: FontWeight.w700, color: light ? Colors.white : violetDark)),
      );
}

/// Caja de texto para montos: Enter confirma.
class MoneyField extends StatelessWidget {
  const MoneyField({super.key, required this.controller, this.label, this.onSubmit, this.autofocus = true, this.onChanged});
  final TextEditingController controller;
  final String? label;
  final VoidCallback? onSubmit;
  final bool autofocus;
  final ValueChanged<String>? onChanged;
  @override
  Widget build(BuildContext context) => TextField(
        controller: controller,
        autofocus: autofocus,
        style: const TextStyle(fontSize: 26, fontWeight: FontWeight.w800),
        keyboardType: const TextInputType.numberWithOptions(decimal: true),
        inputFormatters: [FilteringTextInputFormatter.allow(RegExp(r'[0-9.,]'))],
        decoration: InputDecoration(labelText: label, prefixText: '\$ '),
        onChanged: onChanged,
        onSubmitted: (_) => onSubmit?.call(),
      );
}

/// Pide el PIN de un dueño y devuelve su token (o null si se cancela).
Future<String?> askOwner(BuildContext context, Caja caja, String title) async {
  final owners = caja.cashiers.where((c) => c['is_owner'] == true).toList();
  if (owners.isEmpty) {
    toast(context, 'No hay ningún dueño cargado. Crealo en el panel: Caja (punto de venta).', error: true);
    return null;
  }
  return showDialog<String>(context: context, builder: (_) => _OwnerDialog(caja: caja, title: title, owners: owners));
}

class _OwnerDialog extends StatefulWidget {
  const _OwnerDialog({required this.caja, required this.title, required this.owners});
  final Caja caja;
  final String title;
  final List<Map<String, dynamic>> owners;
  @override
  State<_OwnerDialog> createState() => _OwnerDialogState();
}

class _OwnerDialogState extends State<_OwnerDialog> {
  late int owner = (widget.caja.isOwner ? widget.caja.cashier!['id'] : widget.owners.first['id']) as int;
  final pin = TextEditingController();
  String? error;
  bool busy = false;

  Future<void> go() async {
    if (busy) return;
    setState(() => busy = true);
    try {
      final t = await widget.caja.ownerToken(owner, pin.text.trim());
      if (mounted) Navigator.pop(context, t);
    } on ApiError catch (e) {
      setState(() {
        error = e.offline ? 'Hace falta internet para validar el PIN del dueño.' : e.message;
        busy = false;
        pin.clear();
      });
    }
  }

  @override
  Widget build(BuildContext context) => AlertDialog(
        title: Text(widget.title),
        content: SizedBox(
          width: 380,
          child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.stretch, children: [
            const Text('Necesita la autorización de un dueño.', style: TextStyle(color: muted)),
            const SizedBox(height: 14),
            DropdownButtonFormField<int>(
              initialValue: owner,
              decoration: const InputDecoration(labelText: 'Dueño'),
              items: [for (final o in widget.owners) DropdownMenuItem(value: o['id'] as int, child: Text(o['name'].toString()))],
              onChanged: (v) => setState(() => owner = v ?? owner),
            ),
            const SizedBox(height: 12),
            TextField(
              controller: pin,
              autofocus: true,
              obscureText: true,
              maxLength: 6,
              keyboardType: TextInputType.number,
              inputFormatters: [FilteringTextInputFormatter.digitsOnly],
              style: const TextStyle(fontSize: 24, letterSpacing: 8),
              decoration: const InputDecoration(labelText: 'PIN', counterText: ''),
              onSubmitted: (_) => go(),
            ),
            if (error != null) Padding(padding: const EdgeInsets.only(top: 10), child: Text(error!, style: const TextStyle(color: red))),
          ]),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(context), child: const Text('Cancelar (Esc)')),
          FilledButton(onPressed: busy ? null : go, child: const Text('Autorizar')),
        ],
      );
}

// ---------------------------------------------------------------- vincular

class LinkScreen extends StatefulWidget {
  const LinkScreen({super.key, required this.caja});
  final Caja caja;
  @override
  State<LinkScreen> createState() => _LinkScreenState();
}

class _LinkScreenState extends State<LinkScreen> {
  final email = TextEditingController();
  final password = TextEditingController();
  String? error;
  bool busy = false;

  Future<void> go() async {
    setState(() {
      busy = true;
      error = null;
    });
    try {
      await widget.caja.link(email.text.trim(), password.text);
    } on ApiError catch (e) {
      if (mounted) setState(() => error = e.message);
    } finally {
      password.clear();
      if (mounted) setState(() => busy = false);
    }
  }

  @override
  Widget build(BuildContext context) => Scaffold(
        body: Row(children: [
          Expanded(
            child: Container(
              color: dark,
              padding: const EdgeInsets.all(56),
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                logo(size: 26),
                const Spacer(),
                const Text('Vendé en el mostrador\ny sumale puntos a tus clientes.',
                    style: TextStyle(color: Colors.white, fontSize: 38, fontWeight: FontWeight.w800, height: 1.15)),
                const SizedBox(height: 18),
                const Text('Cada venta imprime un QR de Puntos Trappi. El cliente lo escanea y los puntos quedan en su cuenta.',
                    style: TextStyle(color: Colors.white70, fontSize: 17)),
                const Spacer(),
                const Text('Funciona sin internet: las ventas se guardan y se suben solas.', style: TextStyle(color: Colors.white54)),
              ]),
            ),
          ),
          Expanded(
            child: Center(
              child: SizedBox(
                width: 420,
                child: AutofillGroup(
                  child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.stretch, children: [
                    const Text('Vincular esta compu', style: TextStyle(fontSize: 28, fontWeight: FontWeight.w800)),
                    const SizedBox(height: 8),
                    const Text('Entrá con el usuario de tu local en Trappi (el mismo del panel). Se hace una sola vez.', style: TextStyle(color: muted)),
                    const SizedBox(height: 24),
                    TextField(controller: email, autofocus: true, decoration: const InputDecoration(labelText: 'Email'), onSubmitted: (_) => go()),
                    const SizedBox(height: 12),
                    TextField(controller: password, obscureText: true, decoration: const InputDecoration(labelText: 'Contraseña'), onSubmitted: (_) => go()),
                    if (error != null) Padding(padding: const EdgeInsets.only(top: 12), child: Text(error!, style: const TextStyle(color: red))),
                    const SizedBox(height: 20),
                    FilledButton(onPressed: busy ? null : go, child: Text(busy ? 'Vinculando…' : 'Vincular caja')),
                    const SizedBox(height: 14),
                    const Text('La contraseña no se guarda en la compu: Trappi le da a la caja una llave propia que podés anular desde el panel.',
                        style: TextStyle(color: muted, fontSize: 13)),
                  ]),
                ),
              ),
            ),
          ),
        ]),
      );
}

// ---------------------------------------------------------------- cajero (PIN)

class CashierScreen extends StatefulWidget {
  const CashierScreen({super.key, required this.caja});
  final Caja caja;
  @override
  State<CashierScreen> createState() => _CashierScreenState();
}

class _CashierScreenState extends State<CashierScreen> {
  Map<String, dynamic>? chosen;
  String pin = '';
  String? error;
  bool busy = false;
  final focus = FocusNode();

  Future<void> submit() async {
    if (chosen == null || pin.length < 4 || busy) return;
    setState(() => busy = true);
    try {
      await widget.caja.login(chosen!['id'] as int, pin);
    } on ApiError catch (e) {
      if (mounted) {
        setState(() {
          error = e.offline ? 'Sin internet no se puede entrar. Revisá la conexión.' : e.message;
          pin = '';
        });
      }
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }

  void key(String k) {
    setState(() {
      error = null;
      if (k == '<') {
        if (pin.isNotEmpty) pin = pin.substring(0, pin.length - 1);
      } else if (pin.length < 6) {
        pin += k;
      }
    });
  }

  KeyEventResult onKey(FocusNode _, KeyEvent e) {
    if (e is! KeyDownEvent || chosen == null) return KeyEventResult.ignored;
    final c = e.character;
    if (c != null && RegExp(r'^\d$').hasMatch(c)) {
      key(c);
      return KeyEventResult.handled;
    }
    if (e.logicalKey == LogicalKeyboardKey.backspace) {
      key('<');
      return KeyEventResult.handled;
    }
    if (e.logicalKey == LogicalKeyboardKey.enter || e.logicalKey == LogicalKeyboardKey.numpadEnter) {
      submit();
      return KeyEventResult.handled;
    }
    if (e.logicalKey == LogicalKeyboardKey.escape) {
      setState(() => chosen = null);
      return KeyEventResult.handled;
    }
    return KeyEventResult.ignored;
  }

  @override
  Widget build(BuildContext context) {
    final caja = widget.caja;
    final list = caja.cashiers;
    return Scaffold(
      body: Focus(
        focusNode: focus,
        autofocus: true,
        onKeyEvent: onKey,
        child: Column(children: [
          _TopBar(caja: caja, simple: true),
          Expanded(
            child: Center(
              child: chosen == null
                  ? Column(mainAxisSize: MainAxisSize.min, children: [
                      Text(caja.store['name']?.toString() ?? '', style: const TextStyle(fontSize: 30, fontWeight: FontWeight.w800)),
                      const SizedBox(height: 6),
                      const Text('¿Quién atiende?', style: TextStyle(fontSize: 18, color: muted)),
                      const SizedBox(height: 28),
                      if (list.isEmpty)
                        const SizedBox(
                          width: 480,
                          child: Text('Todavía no hay cajeros. Crealos en el panel de Trappi, en "Caja (punto de venta)", y tocá Actualizar.',
                              textAlign: TextAlign.center, style: TextStyle(fontSize: 16)),
                        ),
                      Wrap(spacing: 16, runSpacing: 16, alignment: WrapAlignment.center, children: [
                        for (final c in list)
                          InkWell(
                            borderRadius: BorderRadius.circular(18),
                            onTap: () => setState(() {
                              chosen = c;
                              pin = '';
                              error = null;
                              focus.requestFocus();
                            }),
                            child: Container(
                              width: 170,
                              height: 164,
                              padding: const EdgeInsets.symmetric(vertical: 24),
                              decoration: BoxDecoration(color: Colors.white, borderRadius: BorderRadius.circular(18), border: Border.all(color: line)),
                              child: Column(children: [
                                CircleAvatar(
                                  radius: 30,
                                  backgroundColor: violetSoft,
                                  child: Text(c['name'].toString().characters.first.toUpperCase(),
                                      style: const TextStyle(fontSize: 24, fontWeight: FontWeight.w800, color: violet)),
                                ),
                                const SizedBox(height: 12),
                                Text(c['name'].toString(), style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 16)),
                                if (c['is_owner'] == true) const Text('Dueño', style: TextStyle(color: muted, fontSize: 13)),
                              ]),
                            ),
                          ),
                      ]),
                      const SizedBox(height: 28),
                      OutlinedButton.icon(onPressed: caja.refresh, icon: const Icon(Icons.refresh), label: const Text('Actualizar')),
                    ])
                  : SizedBox(
                      width: 340,
                      child: Column(mainAxisSize: MainAxisSize.min, children: [
                        Text('Hola, ${chosen!['name']}', style: const TextStyle(fontSize: 26, fontWeight: FontWeight.w800)),
                        const SizedBox(height: 4),
                        const Text('Poné tu PIN', style: TextStyle(color: muted)),
                        const SizedBox(height: 20),
                        Row(mainAxisAlignment: MainAxisAlignment.center, children: [
                          for (var i = 0; i < 6; i++)
                            Container(
                              margin: const EdgeInsets.all(6),
                              width: 16,
                              height: 16,
                              decoration: BoxDecoration(
                                shape: BoxShape.circle,
                                color: i < pin.length ? violet : Colors.white,
                                border: Border.all(color: i < pin.length ? violet : line, width: 2),
                              ),
                            ),
                        ]),
                        SizedBox(height: 26, child: error == null ? null : Text(error!, style: const TextStyle(color: red))),
                        GridView.count(
                          shrinkWrap: true,
                          crossAxisCount: 3,
                          mainAxisSpacing: 10,
                          crossAxisSpacing: 10,
                          childAspectRatio: 1.5,
                          children: [
                            for (final k in ['1', '2', '3', '4', '5', '6', '7', '8', '9', '<', '0', 'OK'])
                              FilledButton.tonal(
                                onPressed: busy ? null : () => k == 'OK' ? submit() : key(k),
                                style: FilledButton.styleFrom(
                                  backgroundColor: k == 'OK' ? violet : Colors.white,
                                  foregroundColor: k == 'OK' ? Colors.white : ink,
                                  shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14), side: const BorderSide(color: line)),
                                ),
                                child: k == '<' ? const Icon(Icons.backspace_outlined) : Text(k, style: const TextStyle(fontSize: 22, fontWeight: FontWeight.w700)),
                              ),
                          ],
                        ),
                        const SizedBox(height: 16),
                        TextButton(onPressed: () => setState(() => chosen = null), child: const Text('Volver (Esc)')),
                      ]),
                    ),
            ),
          ),
        ]),
      ),
    );
  }
}

// ---------------------------------------------------------------- abrir caja

class OpenShiftScreen extends StatefulWidget {
  const OpenShiftScreen({super.key, required this.caja});
  final Caja caja;
  @override
  State<OpenShiftScreen> createState() => _OpenShiftScreenState();
}

class _OpenShiftScreenState extends State<OpenShiftScreen> {
  final amount = TextEditingController(text: '0');
  String? error;
  bool busy = false;

  Future<void> go() async {
    final v = parseMoney(amount.text) ?? -1;
    if (v < 0) {
      setState(() => error = 'Poné el efectivo con el que arranca la caja.');
      return;
    }
    setState(() => busy = true);
    try {
      await widget.caja.openShift(v);
    } on ApiError catch (e) {
      if (mounted) setState(() => error = e.offline ? 'Hace falta internet para abrir la caja.' : e.message);
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }

  @override
  Widget build(BuildContext context) => Scaffold(
        body: Column(children: [
          _TopBar(caja: widget.caja, simple: true),
          Expanded(
            child: Center(
              child: SizedBox(
                width: 420,
                child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.stretch, children: [
                  const Text('Abrir la caja', style: TextStyle(fontSize: 28, fontWeight: FontWeight.w800)),
                  const SizedBox(height: 6),
                  const Text('¿Con cuánto efectivo arranca? (el cambio que hay en el cajón)', style: TextStyle(color: muted)),
                  const SizedBox(height: 20),
                  MoneyField(controller: amount, label: 'Fondo inicial', onSubmit: go),
                  if (error != null) Padding(padding: const EdgeInsets.only(top: 10), child: Text(error!, style: const TextStyle(color: red))),
                  const SizedBox(height: 18),
                  FilledButton(onPressed: busy ? null : go, child: const Text('Abrir caja (Enter)')),
                  const SizedBox(height: 10),
                  TextButton(onPressed: widget.caja.logout, child: const Text('Cambiar de cajero')),
                ]),
              ),
            ),
          ),
        ]),
      );
}

// ---------------------------------------------------------------- barra superior

class _TopBar extends StatelessWidget {
  const _TopBar({required this.caja, this.simple = false, this.onSettings});
  final Caja caja;
  final bool simple;
  final VoidCallback? onSettings;

  @override
  Widget build(BuildContext context) {
    final s = caja.shift;
    return Container(
      color: dark,
      padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 12),
      child: Row(children: [
        logo(size: 18),
        const SizedBox(width: 18),
        Text(caja.store['name']?.toString() ?? '', style: const TextStyle(color: Colors.white70, fontSize: 15)),
        const Spacer(),
        if (caja.notice != null)
          Flexible(
            flex: 3,
            child: Container(
              padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
              decoration: BoxDecoration(color: caja.online ? yellow : const Color(0xFFFFE4E1), borderRadius: BorderRadius.circular(20)),
              child: Text(caja.notice!, overflow: TextOverflow.ellipsis, style: const TextStyle(color: ink, fontWeight: FontWeight.w600, fontSize: 13)),
            ),
          ),
        const SizedBox(width: 14),
        _Pill(icon: caja.online ? Icons.wifi : Icons.wifi_off, text: caja.online ? 'En línea' : 'Sin internet', ok: caja.online),
        if (caja.pendingCount > 0) ...[
          const SizedBox(width: 8),
          _Pill(icon: Icons.cloud_upload_outlined, text: '${caja.pendingCount} por subir', ok: false),
        ],
        if (!simple && s != null) ...[
          const SizedBox(width: 8),
          // lo que debería haber en el cajón (fondo + efectivo + ingresos - retiros) y lo vendido en el turno;
          // en pantallas angostas se achica en vez de cortarse
          Flexible(
            flex: 4,
            child: FittedBox(
              fit: BoxFit.scaleDown,
              alignment: Alignment.centerRight,
              child: Row(mainAxisSize: MainAxisSize.min, children: [
                if (s['expected_cash'] != null) ...[
                  _Pill(icon: Icons.payments_outlined, text: 'En el cajón ${money((s['expected_cash'] as num?) ?? 0)}', ok: true),
                  const SizedBox(width: 8),
                ],
                _Pill(icon: Icons.receipt_long_outlined, text: '${s['sales']} ventas · ${money((s['total'] as num?) ?? 0)}${_since(s['opened_at'])}', ok: true),
              ]),
            ),
          ),
        ],
        if (caja.cashier != null) ...[
          const SizedBox(width: 14),
          const Icon(Icons.person_outline, color: Colors.white70, size: 18),
          const SizedBox(width: 4),
          Text(caja.cashier!['name'].toString(), style: const TextStyle(color: Colors.white, fontWeight: FontWeight.w600)),
        ],
        if (onSettings != null) ...[
          const SizedBox(width: 10),
          TextButton.icon(
            onPressed: onSettings,
            icon: const Icon(Icons.settings_outlined, color: Colors.white70, size: 18),
            label: const Kbd('F12', light: true),
          ),
        ],
      ]),
    );
  }
}

/// " · desde 18:02" (cuándo se abrió el turno, en la hora de la compu).
String _since(Object? iso) {
  final t = DateTime.tryParse(iso?.toString() ?? '')?.toLocal();
  return t == null ? '' : ' · desde ${t.hour.toString().padLeft(2, '0')}:${t.minute.toString().padLeft(2, '0')}';
}

class _Pill extends StatelessWidget {
  const _Pill({required this.icon, required this.text, required this.ok});
  final IconData icon;
  final String text;
  final bool ok;
  @override
  Widget build(BuildContext context) => Container(
        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
        decoration: BoxDecoration(color: ok ? Colors.white10 : const Color(0x33FFD60A), borderRadius: BorderRadius.circular(20)),
        child: Row(mainAxisSize: MainAxisSize.min, children: [
          Icon(icon, size: 15, color: ok ? const Color(0xFF6EE7B7) : yellow),
          const SizedBox(width: 6),
          Text(text, style: const TextStyle(color: Colors.white, fontSize: 13)),
        ]),
      );
}

// ---------------------------------------------------------------- vender

/// Colores suaves para los productos sin foto (uno por sección, siempre el mismo).
const _tints = [Color(0xFFFFE3C2), Color(0xFFFFD9C9), Color(0xFFFFE9B8), Color(0xFFD7F0FF), Color(0xFFEDE4FF), Color(0xFFE3F7E9), Color(0xFFFFF0F5), Color(0xFFE6F0FF)];

/// Un dibujito según el nombre, para encontrar el producto de un vistazo cuando no tiene foto.
String productEmoji(String name) {
  final n = name.toLowerCase();
  const pairs = [
    ('combo', '🎁'), ('hambur', '🍔'), ('burger', '🍔'), ('papa', '🍟'), ('pizza', '🍕'), ('empanada', '🥟'), ('lomo', '🥪'), ('sandw', '🥪'),
    ('milanesa', '🥩'), ('carne', '🥩'), ('pollo', '🍗'), ('chicken', '🍗'), ('sushi', '🍣'), ('roll', '🍣'), ('ensalada', '🥗'), ('veggie', '🥗'),
    ('pasta', '🍝'), ('ravio', '🍝'), ('taco', '🌮'), ('pancho', '🌭'), ('cerveza', '🍺'), ('pinta', '🍺'), ('vino', '🍷'), ('agua', '💧'),
    ('coca', '🥤'), ('gaseosa', '🥤'), ('sprite', '🥤'), ('fanta', '🥤'), ('jugo', '🧃'), ('limonada', '🍋'), ('café', '☕'), ('cafe', '☕'),
    ('té', '🍵'), ('helado', '🍦'), ('torta', '🍰'), ('postre', '🍰'), ('flan', '🍮'), ('alfajor', '🍪'), ('medialuna', '🥐'), ('factura', '🥐'),
    ('aros', '🧅'), ('nugget', '🍗'), ('bebida', '🥤'),
  ];
  for (final (k, e) in pairs) {
    if (n.contains(k)) return e;
  }
  return '';
}

/// Botón de un producto en la grilla: foto (o dibujito y color de su sección), nombre, precio y etiquetas.
class ProductTile extends StatelessWidget {
  const ProductTile({super.key, required this.product, this.shortcut, this.favorite = false, this.noStock = false, this.hasOptions = false, this.promo});
  final Map<String, dynamic> product;
  final int? shortcut;
  final bool favorite, noStock, hasOptions;
  final String? promo;

  @override
  Widget build(BuildContext context) {
    final name = product['name'].toString();
    final image = (product['image'] ?? '').toString();
    final tint = _tints[((product['section_id'] as int?) ?? name.codeUnitAt(0)) % _tints.length];
    final emoji = productEmoji(name);
    final fallback = Container(
      color: noStock ? const Color(0xFFF0EEF3) : tint,
      alignment: Alignment.center,
      child: emoji.isNotEmpty
          ? Text(emoji, style: const TextStyle(fontSize: 34))
          : Text(name.isEmpty ? '?' : name[0].toUpperCase(), style: TextStyle(fontSize: 30, fontWeight: FontWeight.w900, color: ink.withValues(alpha: .35))),
    );
    return Opacity(
      opacity: noStock ? .5 : 1,
      child: Container(
        decoration: BoxDecoration(borderRadius: BorderRadius.circular(14), border: Border.all(color: line)),
        clipBehavior: Clip.antiAlias,
        child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          SizedBox(
            height: 66,
            child: Stack(fit: StackFit.expand, children: [
              image.startsWith('http')
                  ? Image.network(image, fit: BoxFit.cover, errorBuilder: (_, _, _) => fallback, gaplessPlayback: true)  // sin internet: el dibujito
                  : fallback,
              Positioned(
                left: 6,
                top: 6,
                child: Row(children: [
                  if (shortcut != null) Kbd('$shortcut'),
                  if (favorite) const Padding(padding: EdgeInsets.only(left: 4), child: Text('⭐', style: TextStyle(fontSize: 12))),
                ]),
              ),
              if (noStock || promo != null)
                Positioned(
                  right: 6,
                  top: 6,
                  child: Container(
                    constraints: const BoxConstraints(maxWidth: 110),
                    padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 2),
                    decoration: BoxDecoration(color: noStock ? const Color(0xFFFBE9E6) : const Color(0xFFFDF2D8), borderRadius: BorderRadius.circular(20)),
                    child: Text(noStock ? 'Agotado' : '🏷 $promo',
                        maxLines: 1, overflow: TextOverflow.ellipsis,
                        style: TextStyle(fontSize: 11, fontWeight: FontWeight.w800, color: noStock ? red : orange)),
                  ),
                ),
              if (hasOptions && !noStock)
                const Positioned(right: 6, bottom: 4, child: Icon(Icons.tune, size: 15, color: muted)),
            ]),
          ),
          Expanded(
            child: Padding(
              padding: const EdgeInsets.fromLTRB(10, 6, 10, 8),
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text(name, maxLines: 2, overflow: TextOverflow.ellipsis, style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 14, height: 1.15)),
                const Spacer(),
                Text(money(product['price'] as num), style: const TextStyle(color: violet, fontWeight: FontWeight.w800, fontSize: 16)),
              ]),
            ),
          ),
        ]),
      ),
    );
  }
}

class SellScreen extends StatefulWidget {
  const SellScreen({super.key, required this.caja});
  final Caja caja;
  @override
  State<SellScreen> createState() => _SellScreenState();
}

class _SellScreenState extends State<SellScreen> {
  final rootFocus = FocusNode();
  final searchFocus = FocusNode();
  final nameFocus = FocusNode();
  final search = TextEditingController();
  final name = TextEditingController();
  int? section; // -1 = los más vendidos
  final Map<Object, int> _reprints = {}; // reimpresiones por venta: desde la segunda la autoriza el dueño
  bool salon = false; // mostrando el plano de las mesas
  String _buffer = '';
  Timer? _bufferTimer;
  bool _dialog = false;
  int mult = 1; // supermercado: "3 ×" y el próximo producto entra tres veces
  bool returning = false; // tiendas: el próximo producto es lo que el cliente devuelve (cambio)

  Caja get caja => widget.caja;

  @override
  void dispose() {
    _bufferTimer?.cancel();
    caja.removeListener(_syncName);
    rootFocus.dispose();
    searchFocus.dispose();
    nameFocus.dispose();
    super.dispose();
  }

  @override
  void initState() {
    super.initState();
    caja.addListener(_syncName);
    if (caja.favorites.isNotEmpty || caja.isKiosk) section = -1;
  }

  /// El nombre del cliente vive en la caja (se borra al cobrar o al retomar un ticket en espera).
  void _syncName() {
    if (!nameFocus.hasFocus && name.text != caja.customerName) name.text = caja.customerName;
  }

  /// Agrega un producto: si tiene opciones en el menú (gustos, punto, extras) primero se eligen.
  Future<void> pick(Map<String, dynamic> p, {int? grams}) async {
    if (_blocked()) return;
    if (caja.byWeight(p)) {
      grams ??= await dialog<int>((_) => WeightDialog(product: p));
      if (grams != null) caja.addProduct(p, grams: grams);
      if (mounted) setState(() => mult = 1);
      return;
    }
    if (caja.isShop) {
      final back = returning;
      if (caja.groupsOf(p).isEmpty) {
        caja.addProduct(p, back: back);
      } else {
        final r = await dialog<(List<Map<String, dynamic>>, String, int)>((_) => OptionsDialog(product: p, groups: caja.groupsOf(p), shop: true, returning: back));
        if (r == null) return;
        caja.addProduct(p, modifiers: r.$1, quantity: r.$3, back: back);
      }
      if (back && mounted) setState(() => returning = false);
      return;
    }
    if (caja.groupsOf(p).isEmpty) {
      caja.addProduct(p, quantity: mult);
      if (mult != 1) setState(() => mult = 1);
      _stockWarning(p);
      return;
    }
    final r = await dialog<(List<Map<String, dynamic>>, String, int)>((_) => OptionsDialog(product: p, groups: caja.groupsOf(p)));
    if (r != null) caja.addProduct(p, modifiers: r.$1, note: r.$2, quantity: r.$3);
  }

  /// Supermercado: lo que va escribiendo en la barra (nombre o parte del código).
  List<Map<String, dynamic>> _matches(String text) {
    final q = _norm(text);
    if (q.length < 2) return [];
    return caja.products.where((p) => _norm(p['name'].toString()).contains(q) || (p['barcode'] ?? '').toString().startsWith(q)).take(6).toList();
  }

  /// Supermercado: avisa cuando quedan pocos de lo que acaba de pasar (para reponer a tiempo).
  String? lowStock;
  void _stockWarning(Map<String, dynamic> p) {
    if (!caja.isSuper) return;
    final left = caja.stockLeft(p['id'] as int);
    setState(() => lowStock = left != null && left <= 3 ? (left <= 0 ? '${p['name']}: no queda más en el sistema. Revisá el stock.' : '${p['name']}: quedan $left. Avisá para reponer.') : lowStock);
  }

  List<Map<String, dynamic>> get visible {
    final q = _norm(search.text);
    if (section == -1 && q.isEmpty) return caja.favorites;
    return caja.products.where((p) {
      if (section != null && section != -1 && p['section_id'] != section) return false;
      if (q.isEmpty) return true;
      return _norm(p['name'].toString()).contains(q) || (p['barcode'] ?? '').toString().contains(q);
    }).toList();
  }

  static String _norm(String s) => s
      .toLowerCase()
      .replaceAll(RegExp('[áà]'), 'a')
      .replaceAll(RegExp('[éè]'), 'e')
      .replaceAll(RegExp('[íì]'), 'i')
      .replaceAll(RegExp('[óò]'), 'o')
      .replaceAll(RegExp('[úùü]'), 'u')
      .trim();

  Future<T?> dialog<T>(Widget Function(BuildContext) builder) async {
    _dialog = true;
    final r = await showDialog<T>(context: context, builder: builder);
    _dialog = false;
    if (mounted) rootFocus.requestFocus();
    return r;
  }

  /// Con un pago de Puntos Trappi aplicado el ticket queda fijo (el cliente confirmó ese total).
  bool _blocked() {
    if (!caja.locked) return false;
    toast(context, 'El ticket tiene un pago con Puntos Trappi. Para cambiarlo, cancelá los puntos (F4).', error: true);
    return true;
  }

  /// El lector de código de barras "tipea" muy rápido y termina con Enter. Una tecla sola del 1 al 9
  /// (sin nada más enseguida) carga el producto rápido de ese número.
  void _flushBuffer() {
    _bufferTimer?.cancel();
    final b = _buffer;
    _buffer = '';
    if (b.isEmpty) return;
    if (RegExp(r'^\d+$').hasMatch(b) && _blocked()) return;
    if (caja.isSuper) {
      setState(() {});
      final hit = caja.scan(b);
      if (hit != null) {
        pick(hit.$1, grams: hit.$2);
        return;
      }
      final found = _matches(b);
      if (found.isNotEmpty && !RegExp(r'^\d+$').hasMatch(b)) {
        pick(found.first);
      } else {
        toast(context, 'No hay ningún producto con «$b». Si es un código nuevo, cargalo en el panel (Productos → Código de barras).', error: true);
      }
      return;
    }
    if (b.length == 1 && RegExp(caja.isKiosk ? r'^[0-9]$' : r'^[1-9]$').hasMatch(b)) {
      final i = b == '0' ? 9 : int.parse(b) - 1;
      if (i < caja.quick.length) pick(caja.quick[i]);
      return;
    }
    if (RegExp(r'^\d{3,}$').hasMatch(b) || b.length >= 6) {
      final hit = caja.scan(b);
      if (hit != null) {
        pick(hit.$1, grams: hit.$2);
      } else {
        toast(context, 'No hay ningún producto con el código $b. Cargalo en el panel (Productos → Código de barras).', error: true);
      }
      return;
    }
    // Alguien empezó a escribir un nombre: se pasa al buscador.
    search.text = b;
    search.selection = TextSelection.collapsed(offset: b.length);
    searchFocus.requestFocus();
    setState(() {});
  }

  KeyEventResult onKey(FocusNode _, KeyEvent e) {
    if (_dialog || e is KeyUpEvent) return KeyEventResult.ignored;
    final k = e.logicalKey;
    if (HardwareKeyboard.instance.isControlPressed) {
      final ctrl = <LogicalKeyboardKey, VoidCallback>{
        LogicalKeyboardKey.keyE: cashMovement,
        if (caja.feature('customers')) LogicalKeyboardKey.keyK: customerLookup,
        if (caja.feature('report')) LogicalKeyboardKey.keyR: dayReport,
        if (caja.tables.isNotEmpty) LogicalKeyboardKey.keyS: toggleSalon,
        if (caja.table != null) LogicalKeyboardKey.keyM: sendKitchen,
        if (caja.table != null) LogicalKeyboardKey.keyP: preBill,
        if (caja.table != null) LogicalKeyboardKey.keyD: splitBill,
      }[k];
      if (ctrl != null) {
        if (e is KeyDownEvent) ctrl();
        return KeyEventResult.handled;
      }
    }
    if (salon && caja.table == null && k == LogicalKeyboardKey.escape) {
      if (e is KeyDownEvent) setState(() => salon = false);
      return KeyEventResult.handled;
    }
    final fn = <LogicalKeyboardKey, VoidCallback>{
      LogicalKeyboardKey.f1: phoneOrder,
      LogicalKeyboardKey.f5: editNote,
      LogicalKeyboardKey.f11: holdOrResume,
      LogicalKeyboardKey.f2: charge,
      if (!caja.isSuper) LogicalKeyboardKey.f3: () => searchFocus.requestFocus(),
      LogicalKeyboardKey.f4: pointsPay,
      LogicalKeyboardKey.f6: freeAmount,
      LogicalKeyboardKey.f7: discount,
      LogicalKeyboardKey.f8: caja.isShop ? exchange : reprint,
      LogicalKeyboardKey.f9: sales,
      LogicalKeyboardKey.f10: closeShift,
      LogicalKeyboardKey.f12: settings,
    }[k];
    if (fn != null) {
      if (e is KeyDownEvent) fn();
      return KeyEventResult.handled;
    }
    if (nameFocus.hasFocus) {
      if (k == LogicalKeyboardKey.escape || k == LogicalKeyboardKey.enter || k == LogicalKeyboardKey.numpadEnter) {
        rootFocus.requestFocus();
        return KeyEventResult.handled;
      }
      return KeyEventResult.ignored;
    }
    if (searchFocus.hasFocus) {
      if (k == LogicalKeyboardKey.escape) {
        search.clear();
        rootFocus.requestFocus();
        setState(() {});
        return KeyEventResult.handled;
      }
      return KeyEventResult.ignored;
    }
    if (k == LogicalKeyboardKey.enter || k == LogicalKeyboardKey.numpadEnter) {
      // kiosco: Enter solo (sin nada escrito) cobra en efectivo justo
      if (e is KeyDownEvent) caja.isKiosk && _buffer.isEmpty && caja.cart.isNotEmpty ? quickCharge('efectivo') : _flushBuffer();
      return KeyEventResult.handled;
    }
    if (_buffer.isEmpty) {
      if (k == LogicalKeyboardKey.add || k == LogicalKeyboardKey.numpadAdd || e.character == '+') {
        if (!_blocked()) caja.changeQty(1);
        return KeyEventResult.handled;
      }
      if (k == LogicalKeyboardKey.minus || k == LogicalKeyboardKey.numpadSubtract) {
        if (e is KeyDownEvent) lessOrRemove(-1);
        return KeyEventResult.handled;
      }
      if (k == LogicalKeyboardKey.delete) {
        if (e is KeyDownEvent) lessOrRemove(0);
        return KeyEventResult.handled;
      }
      if (k == LogicalKeyboardKey.arrowUp && caja.cart.isNotEmpty) {
        caja.select((caja.selected - 1).clamp(0, caja.cart.length - 1));
        return KeyEventResult.handled;
      }
      if (k == LogicalKeyboardKey.arrowDown && caja.cart.isNotEmpty) {
        caja.select((caja.selected + 1).clamp(0, caja.cart.length - 1));
        return KeyEventResult.handled;
      }
      if (k == LogicalKeyboardKey.escape && caja.table != null && e is KeyDownEvent) {
        backToSalon();
        return KeyEventResult.handled;
      }
      if (k == LogicalKeyboardKey.escape && caja.cart.isNotEmpty && e is KeyDownEvent) {
        clearTicket();
        return KeyEventResult.handled;
      }
    }
    final c = e.character;
    if (caja.isSuper) {
      // la barra de arriba: el lector "tipea" el código y Enter; el cajero escribe un nombre, o "3 *" para multiplicar
      if (k == LogicalKeyboardKey.backspace) {
        if (_buffer.isNotEmpty) setState(() => _buffer = _buffer.substring(0, _buffer.length - 1));
        return KeyEventResult.handled;
      }
      if (k == LogicalKeyboardKey.escape) {
        if (e is KeyDownEvent) setState(() => _buffer.isNotEmpty ? _buffer = '' : mult = 1);
        return KeyEventResult.handled;
      }
      if (c == '*' || k == LogicalKeyboardKey.numpadMultiply) {
        if (e is KeyDownEvent) multiply();
        return KeyEventResult.handled;
      }
      if (c != null && c.length == 1 && RegExp(r'[0-9A-Za-zñÑáéíóúÁÉÍÓÚ\-., ]').hasMatch(c)) {
        setState(() => _buffer += c);
        return KeyEventResult.handled;
      }
      return KeyEventResult.ignored;
    }
    if (c != null && c.length == 1 && RegExp(r'[0-9A-Za-zñÑáéíóúÁÉÍÓÚ\- ]').hasMatch(c)) {
      _buffer += c;
      _bufferTimer?.cancel();
      _bufferTimer = Timer(const Duration(milliseconds: 140), _flushBuffer);
      return KeyEventResult.handled;
    }
    return KeyEventResult.ignored;
  }

  /// "3 ×": lo que está escrito en la barra pasa a ser la cantidad del próximo producto.
  void multiply() {
    final n = int.tryParse(_buffer.trim());
    if (n == null || n < 1 || n > 999) {
      toast(context, 'Escribí la cantidad y después tocá × (por ejemplo 3 ×) y pasá el producto.');
      return;
    }
    setState(() {
      mult = n;
      _buffer = '';
    });
  }

  /// Teclado en pantalla del supermercado.
  void typeKey(String k) {
    setState(() => _buffer = k == '⌫' ? (_buffer.isEmpty ? '' : _buffer.substring(0, _buffer.length - 1)) : _buffer + k);
    rootFocus.requestFocus();
  }

  Future<void> clearTicket() async {
    final ok = await dialog<bool>((c) => AlertDialog(
          title: const Text('¿Borrar el ticket?'),
          content: Text(caja.locked
              ? 'Se sacan todos los productos y se cancela el pago con Puntos Trappi: los puntos vuelven a la cuenta del cliente.'
              : 'Se sacan todos los productos cargados.'),
          actions: [
            TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('No')),
            FilledButton(autofocus: true, onPressed: () => Navigator.pop(c, true), child: const Text('Sí, borrar')),
          ],
        ));
    if (ok != true) return;
    if (caja.locked) {
      try {
        await caja.cancelPointsPay(caja.pointsPayment!['id'] as int);
      } on ApiError catch (e) {
        if (mounted) toast(context, e.offline ? 'Sin internet no se pueden devolver los puntos. Probá de nuevo cuando vuelva.' : e.message, error: true);
        return;
      }
    }
    caja.clearCart();
  }

  Future<void> pointsPay() async {
    if (!caja.pointsPayEnabled) {
      toast(context, 'Pagar con Puntos Trappi no está habilitado para este local.');
      return;
    }
    if (caja.cart.isEmpty) {
      toast(context, 'Cargá el ticket primero: el cliente usa sus puntos sobre el total.');
      return;
    }
    if (caja.locked) {
      final p = caja.pointsPayment!;
      final cancel = await dialog<bool>((c) => AlertDialog(
            title: const Text('Pago con Puntos Trappi'),
            content: Text('${p['customer'] ?? 'El cliente'} ya usó ${p['points']} puntos (-${money(p['discount'] as num)}).\n¿Cancelarlo? Los puntos vuelven a su cuenta.'),
            actions: [
              TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Dejarlo')),
              FilledButton(style: FilledButton.styleFrom(backgroundColor: red), onPressed: () => Navigator.pop(c, true), child: const Text('Cancelar los puntos')),
            ],
          ));
      if (cancel == true) {
        try {
          await caja.cancelPointsPay(p['id'] as int);
          if (mounted) toast(context, 'Pago con puntos cancelado: los puntos volvieron al cliente.');
        } on ApiError catch (e) {
          if (mounted) toast(context, e.offline ? 'Sin internet no se puede cancelar. Probá cuando vuelva.' : e.message, error: true);
        }
      }
      return;
    }
    final r = await dialog<Map<String, dynamic>>((_) => PointsPayDialog(caja: caja));
    if (r != null) caja.applyPointsPay(r);
  }

  /// Tiendas: el próximo producto que se elige es el que el cliente devuelve (resta del ticket y vuelve al stock).
  void exchange() {
    if (_blocked()) return;
    setState(() => returning = !returning);
    if (returning) toast(context, 'Cambio: elegí o escaneá lo que el cliente devuelve. Después cargá lo que se lleva.');
    rootFocus.requestFocus();
  }

  Future<void> charge({String? method}) async {
    if (caja.cart.isEmpty) {
      toast(context, 'Cargá algún producto primero.');
      return;
    }
    if (caja.subtotal < 0) {
      toast(context, 'Lo que devuelve vale más que lo que lleva. Sumá productos o, para devolver la plata, anulá la venta original (F9).', error: true);
      return;
    }
    if (caja.discountNeedsOwner && caja.discountApproval == null) {
      toast(context, 'El descuento es de más del ${caja.freeDiscountPct.toStringAsFixed(0)} %: lo tiene que autorizar el dueño (F7).', error: true);
      return;
    }
    final atTable = caja.table != null;
    if (atTable && caja.unsent.isNotEmpty) await sendKitchen(); // lo que falta va a la cocina antes de cobrar
    if (!mounted) return;
    final r = await dialog<(String, double?, List<Map<String, dynamic>>?, double)>(
        (_) => ChargeDialog(caja: caja, title: atTable ? 'Cobrar ${caja.tableLabel(caja.table!)}' : 'Cobrar', initialMethod: method));
    if (r == null) return;
    await caja.charge(r.$1, r.$2, payments: r.$3, tip: r.$4);
    if (!mounted) return;
    await _afterSale(kitchen: !atTable);
    if (atTable && mounted) setState(() => salon = true);
  }

  /// Kiosco: cobro en dos toques (sin la ventana de cobro): efectivo justo o Mercado Pago.
  Future<void> quickCharge(String method) async {
    if (caja.cart.isEmpty) {
      toast(context, 'Tocá algún producto primero.');
      return;
    }
    if (caja.discountNeedsOwner && caja.discountApproval == null) {
      toast(context, 'El descuento es de más del ${caja.freeDiscountPct.toStringAsFixed(0)} %: lo tiene que autorizar el dueño (F7).', error: true);
      return;
    }
    await caja.charge(method, null);
    if (!mounted) return;
    await _afterSale(kitchen: false);
  }

  Future<void> _afterSale({bool kitchen = true}) async {
    final sale = caja.lastSale!;
    String? printErr;
    if (caja.local.config['printer'] != null) {
      printErr = await printTicket(caja, sale);
      if (kitchen && (caja.kitchenMode == 'print' || caja.kitchenMode == 'both')) printErr ??= await printKitchen(caja, sale);
    }
    if (!mounted) return;
    if (printErr != null) toast(context, printErr, error: true);
    await dialog((_) => SaleDoneDialog(caja: caja));
  }

  // ---------- salón ----------

  void toggleSalon() {
    if (_blocked()) return;
    if (caja.table != null) {
      backToSalon();
      return;
    }
    setState(() => salon = !salon);
    rootFocus.requestFocus();
  }

  Future<void> openTable(int id) async {
    await caja.openTable(id);
    if (!mounted) return;
    setState(() => salon = false);
    rootFocus.requestFocus();
  }

  void backToSalon() {
    caja.leaveTable();
    setState(() => salon = true);
    rootFocus.requestFocus();
  }

  /// Ctrl+M: manda a la cocina lo nuevo de la mesa (comanda impresa y/o tablero).
  Future<void> sendKitchen() async {
    if (caja.table == null) return;
    if (caja.unsent.isEmpty) {
      toast(context, 'No hay nada nuevo para mandar a la cocina.');
      return;
    }
    final ticket = await caja.sendToKitchen();
    if (ticket == null || !mounted) return;
    String? err;
    if (caja.local.config['printer'] != null && (caja.kitchenMode == 'print' || caja.kitchenMode == 'both')) err = await printKitchen(caja, ticket);
    if (mounted) toast(context, err ?? '🍳 Enviado a la cocina.', error: err != null);
  }

  /// Ctrl+P: pre-cuenta impresa para llevar a la mesa (no es un comprobante de pago).
  Future<void> preBill() async {
    if (caja.table == null || caja.cart.isEmpty) return;
    final err = await printTicket(caja, {
      'precuenta': true,
      'table_name': caja.tableLabel(caja.table!),
      'sold_at': DateTime.now().toUtc().toIso8601String(),
      'lines': caja.cart.map((l) => l.preview()).toList(),
      'subtotal': caja.subtotal,
      'promo_discount': caja.promoDiscount,
      'promos': [for (final p in caja.appliedPromos) {'name': p.name, 'amount': p.amount}],
      'discount': caja.discount,
      'total': caja.total,
      'cashier_name': caja.cashier?['name'],
    });
    caja.markBill();
    if (mounted) toast(context, err ?? 'Pre-cuenta impresa.', error: err != null);
  }

  /// Ctrl+D: dividir la cuenta de la mesa (por productos o en partes iguales).
  Future<void> splitBill() async {
    if (caja.table == null || caja.cart.isEmpty || _blocked()) return;
    if (caja.unsent.isNotEmpty) await sendKitchen();
    if (!mounted) return;
    final r = await dialog<Object>((_) => SplitDialog(caja: caja));
    if (r == null || !mounted) return;
    if (r is Map<int, int>) {
      final c = await dialog<(String, double?, List<Map<String, dynamic>>?, double)>(
          (_) => ChargeDialog(caja: caja, amount: caja.totalFor(r), title: 'Cobrar una parte'));
      if (c == null) return;
      final closing = r.length == caja.cart.length && r.entries.every((e) => caja.cart[e.key].quantity == e.value);
      await caja.charge(c.$1, c.$2, payments: c.$3, tip: c.$4, part: closing ? null : r);
      if (!mounted) return;
      await _afterSale(kitchen: false);
      if (closing && mounted) setState(() => salon = true);
    } else if (r is List<Map<String, dynamic>>) {
      await caja.charge(r.length == 1 ? r.first['method'] as String : 'mixto', null, payments: r.length == 1 ? null : r);
      if (!mounted) return;
      await _afterSale(kitchen: false);
      if (mounted) setState(() => salon = true);
    }
  }

  Future<void> moveTable() async {
    if (caja.table == null) return;
    final to = await dialog<int>((_) => MoveTableDialog(caja: caja));
    if (to != null) await caja.moveTable(to);
  }

  /// Bajar o sacar un producto: si ya se mandó a la cocina, lo autoriza el dueño.
  Future<void> lessOrRemove(int delta) async {
    if (_blocked()) return;
    final i = caja.selected;
    if (i < 0 || i >= caja.cart.length) return;
    if (caja.cart[i].sent && !caja.isOwner) {
      final t = await askOwner(context, caja, 'Sacar algo que ya fue a la cocina');
      rootFocus.requestFocus();
      if (t == null) return;
    }
    if (delta == 0) {
      caja.removeSelected();
    } else {
      caja.changeQty(delta);
    }
  }

  // ---------- cliente, agotar y resumen ----------

  /// Ctrl+K: cliente frecuente por teléfono.
  Future<void> customerLookup() async {
    if (_blocked()) return;
    await dialog((_) => CustomerDialog(caja: caja));
  }

  Future<void> stockMenu(Map<String, dynamic> p, Offset at) async {
    final out = p['stock'] != null && (p['stock'] as num) <= 0;
    final action = await showMenu<String>(
      context: context,
      position: RelativeRect.fromLTRB(at.dx, at.dy, at.dx, at.dy),
      items: [
        if (!out) const PopupMenuItem(value: 'out', child: Text('Se terminó: agotar')),
        if (!out) const PopupMenuItem(value: 'tomorrow', child: Text('Agotar hasta mañana')),
        if (out) const PopupMenuItem(value: 'back', child: Text('Hay de nuevo')),
      ],
    );
    rootFocus.requestFocus();
    if (action == null) return;
    try {
      await caja.setStock(p['id'] as int, action);
      if (mounted) toast(context, action == 'back' ? '${p['name']}: disponible otra vez.' : '${p['name']}: agotado (también en la app y la web).');
    } on ApiError catch (e) {
      if (mounted) toast(context, e.offline ? 'Hace falta internet para agotar un producto.' : e.message, error: true);
    }
  }

  /// Ctrl+R: resumen del día (lo ve el dueño).
  Future<void> dayReport() async {
    final token = caja.isOwner ? caja.api.cashierToken : await askOwner(context, caja, 'Resumen del día');
    rootFocus.requestFocus();
    if (token == null || !mounted) return;
    await dialog((_) => DayReportDialog(caja: caja, token: token));
  }

  /// F5: aclaración para la cocina en el producto elegido ("sin cebolla").
  Future<void> editNote() async {
    if (_blocked()) return;
    if (caja.selected < 0 || caja.selected >= caja.cart.length) {
      toast(context, 'Elegí un producto del ticket primero.');
      return;
    }
    final l = caja.cart[caja.selected];
    final r = await dialog<String>((_) => NoteDialog(title: l.name, current: l.note));
    if (r != null) caja.setNote(caja.selected, r);
  }

  /// F11: deja el ticket en espera (si hay uno cargado) o muestra los que están esperando.
  Future<void> holdOrResume() async {
    if (_blocked()) return;
    if (caja.cart.isNotEmpty && caja.held.isEmpty) {
      await caja.hold();
      if (mounted) toast(context, 'Ticket en espera. Lo retomás con F11.');
      return;
    }
    await dialog((_) => HeldDialog(caja: caja));
  }

  /// F1: pedido por teléfono (delivery con tus repartidores o retiro) con lo que está cargado en el ticket.
  Future<void> phoneOrder() async {
    if (_blocked()) return;
    if (caja.cart.isEmpty) {
      toast(context, 'Cargá los productos del pedido primero y después tocá F1.');
      return;
    }
    if (caja.cart.any((l) => l.productId == null)) {
      toast(context, 'En un pedido por teléfono van productos del menú (sacá los montos libres).', error: true);
      return;
    }
    if (caja.discount > 0) {
      toast(context, 'Los pedidos por teléfono van sin descuento manual. Sacalo (F7) y probá de nuevo.', error: true);
      return;
    }
    final r = await dialog<Map<String, dynamic>>((_) => PhoneOrderDialog(caja: caja));
    if (r == null || !mounted) return;
    if (caja.local.config['printer'] != null && caja.kitchenMode != 'off') {
      final err = await printKitchen(caja, r, title: 'PEDIDO POR TELÉFONO');
      if (err != null && mounted) toast(context, err, error: true);
    }
    if (mounted) await dialog((_) => PhoneDoneDialog(order: r));
  }

  /// Ctrl+E: retiro (pago a un proveedor) o ingreso (cambio) de efectivo.
  Future<void> cashMovement() async {
    if (caja.shift == null) {
      toast(context, 'No hay una caja abierta.');
      return;
    }
    final ok = await dialog<bool>((_) => CashMovementDialog(caja: caja));
    if (ok == true && mounted) toast(context, 'Listo: queda en el cierre de caja.');
  }

  Future<void> freeAmount() async {
    if (_blocked()) return;
    final r = await dialog<(String, double)>((_) => const FreeAmountDialog());
    if (r != null) caja.addFree(r.$1, r.$2);
  }

  Future<void> discount() async {
    if (_blocked()) return;
    if (caja.cart.isEmpty) {
      toast(context, 'Cargá algún producto primero.');
      return;
    }
    final r = await dialog<double>((_) => DiscountDialog(subtotal: caja.subtotal, current: caja.discount));
    if (r == null) return;
    // más del 10 % lo autoriza el dueño con su PIN (queda registrado quién)
    if (!caja.isOwner && r > caja.subtotal * caja.freeDiscountPct / 100 + 0.009) {
      if (!mounted) return;
      final token = await askOwner(context, caja, 'Descuento de ${money(r)}');
      if (token == null) return;
      try {
        final approval = await caja.approveDiscount(token, r);
        caja.setDiscount(r, approval: approval);
      } on ApiError catch (e) {
        if (mounted) toast(context, e.offline ? 'Hace falta internet para que el dueño autorice el descuento.' : e.message, error: true);
      } finally {
        rootFocus.requestFocus();
      }
      return;
    }
    caja.setDiscount(r);
  }

  /// La primera reimpresión es libre; desde la segunda la autoriza el dueño (que no se use para cobrar dos veces).
  Future<bool> mayReprint(Object key) async {
    final n = _reprints[key] ?? 0;
    if (n >= 1 && !caja.isOwner) {
      final t = await askOwner(context, caja, 'Reimprimir otra vez');
      rootFocus.requestFocus();
      if (t == null) return false;
    }
    _reprints[key] = n + 1;
    return true;
  }

  Future<void> reprint() async {
    final s = caja.lastSale;
    if (s == null) {
      toast(context, 'Todavía no hay ventas para reimprimir. Las anteriores están en Ventas (F9).');
      return;
    }
    if (!await mayReprint(s['client_uuid'] ?? s['id'] ?? 0)) return;
    final err = await printTicket(caja, s);
    if (mounted) toast(context, err ?? 'Ticket reimpreso.', error: err != null);
  }

  Future<void> sales() => dialog((_) => SalesDialog(caja: caja, mayReprint: mayReprint));

  Future<void> closeShift() async {
    await caja.reloadShift();
    if (!mounted) return;
    if (caja.shift == null) {
      toast(context, 'No hay una caja abierta.');
      return;
    }
    final summary = await dialog<Map<String, dynamic>>((_) => CloseShiftDialog(caja: caja));
    if (summary == null || !mounted) return;
    await dialog((_) => ShiftResultDialog(caja: caja, summary: summary));
    caja.afterClose();
  }

  Future<void> settings() => dialog((_) => SettingsDialog(caja: caja));

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      body: Focus(
        focusNode: rootFocus,
        autofocus: true,
        onKeyEvent: onKey,
        child: ListenableBuilder(
          listenable: caja,
          builder: (context, _) => Column(children: [
            _TopBar(caja: caja, onSettings: settings),
            Expanded(
              child: salon && caja.table == null
                  ? SalonView(caja: caja, onOpen: openTable, onBack: () => setState(() => salon = false))
                  : caja.isKiosk
                      ? Row(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
                          Expanded(child: _kioskCatalog()),
                          SizedBox(width: 380, child: _kioskTicket()),
                        ])
                      : caja.isSuper
                      ? Row(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
                          Expanded(child: _superTicket()),
                          SizedBox(width: 400, child: _superPanel()),
                        ])
                      : Row(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
                          Expanded(child: _catalog()),
                          SizedBox(width: 430, child: _ticket()),
                        ]),
            ),
            _shortcuts(),
          ]),
        ),
      ),
    );
  }

  Widget _catalog() {
    final items = visible;
    final quickIds = {for (var i = 0; i < caja.quick.length; i++) caja.quick[i]['id']: i + 1};
    final favIds = {for (final f in caja.favorites) f['id']};
    return Padding(
      padding: const EdgeInsets.fromLTRB(20, 18, 12, 12),
      child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        TextField(
          controller: search,
          focusNode: searchFocus,
          onChanged: (_) => setState(() {}),
          onSubmitted: (v) {
            final code = caja.byBarcode(v);
            if (_blocked()) {
              search.clear();
            } else if (code != null) {
              pick(code);
              search.clear();
            } else if (items.length == 1) {
              pick(items.first);
              search.clear();
            }
            setState(() {});
            rootFocus.requestFocus();
          },
          decoration: InputDecoration(
            hintText: 'Buscar producto o escanear código…',
            prefixIcon: const Icon(Icons.search),
            suffixIcon: const Padding(padding: EdgeInsets.all(12), child: Kbd('F3')),
            contentPadding: const EdgeInsets.symmetric(vertical: 16),
          ),
        ),
        const SizedBox(height: 12),
        SizedBox(
          height: 40,
          child: ListView(scrollDirection: Axis.horizontal, children: [
            if (caja.tables.isNotEmpty)
              Padding(
                padding: const EdgeInsets.only(right: 8),
                child: ActionChip(
                  avatar: const Icon(Icons.table_restaurant_outlined, size: 18, color: violet),
                  label: Text('Salón · ${caja.tabs.length} abiertas'),
                  onPressed: toggleSalon,
                ),
              ),
            if (caja.favorites.isNotEmpty) _chip('⭐ Más vendidos', section == -1, () => setState(() => section = -1)),
            _chip('Todo', section == null, () => setState(() => section = null)),
            for (final s in caja.sections) _chip(s['name'].toString(), section == s['id'], () => setState(() => section = s['id'] as int)),
          ]),
        ),
        const SizedBox(height: 12),
        Expanded(
          child: items.isEmpty
              ? Center(
                  child: Text(caja.products.isEmpty ? 'El menú está vacío. Cargá productos en el panel de Trappi.' : 'No hay productos con esa búsqueda.',
                      style: const TextStyle(color: muted)))
              : GridView.builder(
                  gridDelegate: const SliverGridDelegateWithMaxCrossAxisExtent(maxCrossAxisExtent: 200, mainAxisExtent: 150, crossAxisSpacing: 12, mainAxisSpacing: 12),
                  itemCount: items.length,
                  itemBuilder: (_, i) {
                    final p = items[i];
                    final n = quickIds[p['id']];
                    final noStock = p['stock'] != null && (p['stock'] as num) <= 0;
                    return Material(
                      color: Colors.white,
                      borderRadius: BorderRadius.circular(14),
                      child: InkWell(
                        borderRadius: BorderRadius.circular(14),
                        onTap: () async {
                          await pick(p);
                          rootFocus.requestFocus();
                        },
                        onSecondaryTapDown: caja.feature('stock') ? (d) => stockMenu(p, d.globalPosition) : null, // clic derecho: agotar
                        onLongPress: caja.feature('stock')
                            ? () {
                                final box = context.findRenderObject() as RenderBox?;
                                stockMenu(p, box == null ? Offset.zero : box.localToGlobal(box.size.center(Offset.zero)));
                              }
                            : null,
                        child: ProductTile(
                          product: p,
                          shortcut: n,
                          favorite: favIds.contains(p['id']) && section != -1,
                          noStock: noStock,
                          hasOptions: caja.groupsOf(p).isNotEmpty,
                          promo: noStock ? null : caja.promoNow(p),
                        ),
                      ),
                    );
                  },
                ),
        ),
      ]),
    );
  }

  Widget _chip(String text, bool on, VoidCallback tap) => Padding(
        padding: const EdgeInsets.only(right: 8),
        child: ChoiceChip(
          label: Text(text),
          selected: on,
          onSelected: (_) {
            tap();
            rootFocus.requestFocus();
          },
          selectedColor: violet,
          labelStyle: TextStyle(color: on ? Colors.white : ink, fontWeight: FontWeight.w600),
          showCheckmark: false,
        ),
      );

  Widget _ticket() {
    final last = caja.lastSale;
    return Container(
      margin: const EdgeInsets.fromLTRB(8, 18, 20, 12),
      decoration: BoxDecoration(color: Colors.white, borderRadius: BorderRadius.circular(18), border: Border.all(color: line)),
      child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(18, 16, 10, 8),
          child: Row(children: [
            if (caja.table != null) ...[
              IconButton(tooltip: 'Volver al salón (Esc)', onPressed: backToSalon, icon: const Icon(Icons.arrow_back), visualDensity: VisualDensity.compact),
              Text(caja.tableLabel(caja.table!), style: const TextStyle(fontSize: 20, fontWeight: FontWeight.w800)),
              const SizedBox(width: 8),
              InkWell(
                borderRadius: BorderRadius.circular(8),
                onTap: () async {
                  final n = await dialog<int>((_) => const GuestsDialog());
                  if (n != null) caja.setGuests(n);
                },
                child: Container(
                  padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                  decoration: BoxDecoration(color: violetSoft, borderRadius: BorderRadius.circular(8)),
                  child: Text('${caja.tabOf(caja.table!)?['guests'] ?? '¿cuántos?'} pers.', style: const TextStyle(color: violetDark, fontWeight: FontWeight.w800)),
                ),
              ),
            ] else ...[
              const Text('Ticket', style: TextStyle(fontSize: 20, fontWeight: FontWeight.w800)),
              const SizedBox(width: 8),
              if (!caja.isShop)
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                decoration: BoxDecoration(color: violetSoft, borderRadius: BorderRadius.circular(8)),
                child: Text('Pedido ${caja.nextCallNumber}', style: const TextStyle(color: violetDark, fontWeight: FontWeight.w800)),
              ),
            ],
            Expanded(
              child: Align(
                alignment: Alignment.centerRight,
                child: FittedBox(
                  fit: BoxFit.scaleDown,
                  child: Row(mainAxisSize: MainAxisSize.min, children: [
                    if (caja.customer != null)
                      InputChip(
                        avatar: const Text('⭐'),
                        label: Text(caja.customer!['name'].toString()),
                        onDeleted: () => caja.setAccount(null),
                        visualDensity: VisualDensity.compact,
                      ),
                    if (caja.held.isNotEmpty && caja.table == null)
                      TextButton.icon(
                        onPressed: () => dialog((_) => HeldDialog(caja: caja)),
                        icon: const Icon(Icons.pause_circle_outline, size: 18, color: orange),
                        label: Text('Espera (${caja.held.length})', style: const TextStyle(color: orange, fontWeight: FontWeight.w700)),
                      ),
                    if (caja.cart.isNotEmpty && caja.table == null)
                      TextButton.icon(onPressed: clearTicket, icon: const Icon(Icons.delete_outline, size: 18), label: Text(caja.held.isEmpty ? 'Borrar (Esc)' : 'Borrar')),
                  ]),
                ),
              ),
            ),
          ]),
        ),
        if (caja.table != null)
          Padding(
            padding: const EdgeInsets.fromLTRB(14, 0, 14, 10),
            child: Row(children: [
              Expanded(child: _tableAction('🍳', 'A cocina', 'Ctrl+M', caja.unsent.isEmpty ? null : sendKitchen, highlight: caja.unsent.isNotEmpty)),
              const SizedBox(width: 6),
              Expanded(child: _tableAction('🧾', 'Pre-cuenta', 'Ctrl+P', caja.cart.isEmpty ? null : preBill)),
              const SizedBox(width: 6),
              Expanded(child: _tableAction('✂️', 'Dividir', 'Ctrl+D', caja.cart.isEmpty ? null : splitBill)),
              const SizedBox(width: 6),
              Expanded(child: _tableAction('↔', 'Mover', '', caja.cart.isEmpty ? null : moveTable)),
            ]),
          )
        else if (caja.isShop)
          Padding(
            padding: const EdgeInsets.fromLTRB(14, 0, 14, 10),
            child: Row(children: [
              Expanded(
                child: OutlinedButton.icon(
                  onPressed: exchange,
                  style: OutlinedButton.styleFrom(
                    backgroundColor: returning ? greenSoft : null,
                    side: BorderSide(color: returning ? green : line, width: returning ? 2 : 1),
                    padding: const EdgeInsets.symmetric(vertical: 12),
                  ),
                  icon: Icon(Icons.swap_horiz, color: returning ? const Color(0xFF0B6B45) : violet),
                  label: Text(returning ? 'Elegí lo que devuelve…' : 'Cambio (F8)', style: TextStyle(fontWeight: FontWeight.w700, color: returning ? const Color(0xFF0B6B45) : ink)),
                ),
              ),
              if (caja.feature('customers')) ...[
                const SizedBox(width: 8),
                Expanded(
                  child: OutlinedButton.icon(
                    onPressed: customerLookup,
                    style: OutlinedButton.styleFrom(padding: const EdgeInsets.symmetric(vertical: 12)),
                    icon: const Icon(Icons.person_search_outlined, color: violet),
                    label: const Text('Cliente (Ctrl+K)', style: TextStyle(fontWeight: FontWeight.w700)),
                  ),
                ),
              ],
            ]),
          )
        else
        Padding(
          padding: const EdgeInsets.fromLTRB(14, 0, 14, 10),
          child: Row(children: [
            Expanded(
              child: TextField(
                controller: name,
                focusNode: nameFocus,
                onChanged: caja.setCustomer,
                textCapitalization: TextCapitalization.words,
                decoration: const InputDecoration(isDense: true, hintText: 'Nombre para llamarlo (opcional)', prefixIcon: Icon(Icons.record_voice_over_outlined, size: 18)),
              ),
            ),
            const SizedBox(width: 8),
            SegmentedButton<String>(
              showSelectedIcon: false,
              style: const ButtonStyle(visualDensity: VisualDensity.compact),
              segments: const [ButtonSegment(value: 'aca', label: Text('Acá')), ButtonSegment(value: 'llevar', label: Text('Llevar'))],
              selected: {if (caja.service.isNotEmpty) caja.service},
              emptySelectionAllowed: true,
              onSelectionChanged: (v) {
                caja.setService(v.isEmpty ? '' : v.first);
                rootFocus.requestFocus();
              },
            ),
          ]),
        ),
        const Divider(height: 1, color: line),
        Expanded(
          child: caja.cart.isEmpty
              ? Center(
                  child: last != null && last['claim'] != null
                      ? Column(mainAxisSize: MainAxisSize.min, children: [
                          const Text('Última venta: sumá tus puntos', style: TextStyle(color: muted)),
                          const SizedBox(height: 10),
                          QrImageView(data: (last['claim'] as Map)['url'].toString(), size: 170),
                          Text('${last['points']} Puntos Trappi · ${(last['claim'] as Map)['code']}', style: const TextStyle(fontWeight: FontWeight.w700)),
                        ])
                      : const Padding(
                          padding: EdgeInsets.all(30),
                          child: Text('Escaneá un producto, tocá uno de la lista o usá las teclas 1 a 9 (los más vendidos).', textAlign: TextAlign.center, style: TextStyle(color: muted)),
                        ),
                )
              : ListView.builder(
                  itemCount: caja.cart.length,
                  itemBuilder: (_, i) {
                    final l = caja.cart[i];
                    final on = i == caja.selected;
                    return InkWell(
                      onTap: () {
                        caja.select(i);
                        rootFocus.requestFocus();
                      },
                      child: Container(
                        color: on ? violetSoft : null,
                        padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
                        child: Row(children: [
                          _qtyButton(Icons.remove, () {
                            caja.select(i);
                            lessOrRemove(-1);
                          }),
                          SizedBox(width: 34, child: Text('${l.quantity}', textAlign: TextAlign.center, style: const TextStyle(fontWeight: FontWeight.w800, fontSize: 16))),
                          _qtyButton(Icons.add, () {
                            caja.select(i);
                            if (!_blocked()) caja.changeQty(1);
                          }),
                          const SizedBox(width: 10),
                          Expanded(
                            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                              Text(l.back ? '↩ Devuelve: ${l.name}' : l.name,
                                  maxLines: 1, overflow: TextOverflow.ellipsis, style: TextStyle(fontWeight: FontWeight.w600, color: l.back ? const Color(0xFF0B6B45) : null)),
                              if (l.modifiers.isNotEmpty) Text('+ ${l.modifiersText}', maxLines: 2, overflow: TextOverflow.ellipsis, style: const TextStyle(color: violetDark, fontSize: 12)),
                              if (l.note.isNotEmpty)
                                Text('✏️ ${l.note}', maxLines: 2, overflow: TextOverflow.ellipsis, style: const TextStyle(color: orange, fontSize: 12, fontWeight: FontWeight.w600)),
                              Text('${money(l.unit)}${caja.table != null ? (l.sent ? '  ·  ✓ en cocina' : '  ·  nuevo') : ''}',
                                  style: TextStyle(color: caja.table != null && !l.sent ? orange : muted, fontSize: 12, fontWeight: caja.table != null && !l.sent ? FontWeight.w700 : null)),
                            ]),
                          ),
                          if (l.productId != null && !caja.isShop)
                            IconButton(
                              tooltip: 'Aclaración (F5)',
                              visualDensity: VisualDensity.compact,
                              icon: Icon(Icons.edit_note, size: 20, color: l.note.isEmpty ? muted : orange),
                              onPressed: () {
                                caja.select(i);
                                editNote();
                              },
                            ),
                          Text(money(l.total), style: const TextStyle(fontWeight: FontWeight.w700)),
                        ]),
                      ),
                    );
                  },
                ),
        ),
        const Divider(height: 1, color: line),
        Padding(
          padding: const EdgeInsets.all(18),
          child: Column(children: [
            if (caja.discount > 0 || caja.locked || caja.promoDiscount > 0) _sum('Subtotal', money(caja.subtotal)),
            for (final p in caja.appliedPromos) _sum('🎉 ${p.name}', '-${money(p.amount)}', color: green),
            if (caja.discount > 0) _sum('Descuento', '-${money(caja.discount)}', color: green),
            if (caja.locked) _sum('⭐ Puntos Trappi${caja.pointsPayment!['customer'] != null ? ' (${caja.pointsPayment!['customer']})' : ''}', '-${money(caja.pointsDiscount)}', color: violet),
            if (caja.discount > 0 || caja.locked || caja.promoDiscount > 0) const SizedBox(height: 6),
            if (caja.cart.isNotEmpty && !caja.locked && caja.pointsPayEnabled)
              Align(
                alignment: Alignment.centerLeft,
                child: TextButton.icon(
                  onPressed: pointsPay,
                  icon: const Text('⭐', style: TextStyle(fontSize: 16)),
                  label: const Row(mainAxisSize: MainAxisSize.min, children: [
                    Flexible(child: Text('Pagar con Puntos Trappi', overflow: TextOverflow.ellipsis)),
                    SizedBox(width: 6),
                    Kbd('F4'),
                  ]),
                ),
              ),
            Row(children: [
              const Text('Total', style: TextStyle(fontSize: 20, fontWeight: FontWeight.w700)),
              const SizedBox(width: 12),
              Expanded(
                child: Align(
                  alignment: Alignment.centerRight,
                  child: FittedBox(fit: BoxFit.scaleDown, child: Text(money(caja.total), style: const TextStyle(fontSize: 34, fontWeight: FontWeight.w900))),
                ),
              ),
            ]),
            const SizedBox(height: 8),
            // cobro rápido: tocar el medio abre el cobro ya en ese medio (COBRAR / F2 abre en efectivo, como siempre)
            Row(children: [
              for (final (i, m) in caja.methods.indexed) ...[
                if (i > 0) const SizedBox(width: 8),
                Expanded(child: _payButton(m['id'].toString(), m['label'].toString())),
              ],
            ]),
            const SizedBox(height: 8),
            SizedBox(
              width: double.infinity,
              child: FilledButton(
                onPressed: caja.cart.isEmpty ? null : charge,
                style: FilledButton.styleFrom(backgroundColor: green, padding: const EdgeInsets.symmetric(vertical: 18)),
                child: const Row(mainAxisAlignment: MainAxisAlignment.center, children: [
                  Text('COBRAR', style: TextStyle(fontSize: 20, fontWeight: FontWeight.w900, letterSpacing: 1)),
                  SizedBox(width: 10),
                  Kbd('F2', light: true),
                ]),
              ),
            ),
          ]),
        ),
      ]),
    );
  }

  // ---------------------------------------------------------------- kiosco

  /// Izquierda: buscador/escáner, pestañas y los 12 botones grandes (teclas 1 a 0).
  Widget _kioskCatalog() {
    final grid = section == -1 && search.text.trim().isEmpty;
    final items = grid ? caja.kioskGrid : visible;
    final keys = {for (var i = 0; i < caja.quick.length; i++) caja.quick[i]['id']: i == 9 ? '0' : '${i + 1}'};
    return Padding(
      padding: const EdgeInsets.fromLTRB(18, 16, 10, 12),
      child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        Row(children: [
          Expanded(
            child: TextField(
              controller: search,
              focusNode: searchFocus,
              onChanged: (_) => setState(() {}),
              onSubmitted: (v) {
                final hit = caja.scan(v);
                if (_blocked()) {
                  search.clear();
                } else if (hit != null) {
                  pick(hit.$1, grams: hit.$2);
                  search.clear();
                } else if (visible.length == 1) {
                  pick(visible.first);
                  search.clear();
                }
                setState(() {});
                rootFocus.requestFocus();
              },
              decoration: const InputDecoration(
                hintText: 'Escaneá o buscá…',
                prefixIcon: Icon(Icons.search),
                suffixIcon: Padding(padding: EdgeInsets.all(12), child: Kbd('F3')),
                contentPadding: EdgeInsets.symmetric(vertical: 14),
              ),
            ),
          ),
        ]),
        const SizedBox(height: 10),
        SizedBox(
          height: 44,
          child: ListView(scrollDirection: Axis.horizontal, children: [
            _chip('Más vendidos', section == -1, () => setState(() => section = -1)),
            for (final sct in caja.sections) _chip(sct['name'].toString(), section == sct['id'], () => setState(() => section = sct['id'] as int)),
            _chip('Todo', section == null, () => setState(() => section = null)),
          ]),
        ),
        const SizedBox(height: 10),
        Expanded(
          child: items.isEmpty
              ? const Center(child: Text('No hay productos con esa búsqueda.', style: TextStyle(color: muted)))
              : LayoutBuilder(builder: (context, box) {
                  const gap = 12.0;
                  // los más vendidos entran justos en tres filas (11 productos + monto libre); buscando, se desplaza
                  final shown = grid ? items.take(11).toList() : items;
                  final h = grid ? (box.maxHeight - gap * 2) / 3 : 150.0;
                  return GridView.builder(
                    physics: grid ? const NeverScrollableScrollPhysics() : null,
                    gridDelegate: SliverGridDelegateWithFixedCrossAxisCount(crossAxisCount: 4, mainAxisExtent: h, crossAxisSpacing: gap, mainAxisSpacing: gap),
                    itemCount: shown.length + 1,
                    itemBuilder: (_, i) => i < shown.length ? _kioskTile(shown[i], keys[shown[i]['id']], i) : _kioskFree(),
                  );
                }),
        ),
      ]),
    );
  }

  static const _kioskTints = [Color(0xFFFFE3C2), Color(0xFFD7F0FF), Color(0xFFFFD9C9), Color(0xFFEDE4FF), Color(0xFFE3F7E9), Color(0xFFFFE9B8), Color(0xFFFFF0F5), Color(0xFFE6F0FF)];

  Widget _kioskTile(Map<String, dynamic> p, String? key, int i) {
    final n = caja.inCart(p['id'] as int);
    final noStock = p['stock'] != null && (p['stock'] as num) <= 0;
    final emoji = productEmoji(p['name'].toString());
    return Opacity(
      opacity: noStock ? .5 : 1,
      child: Material(
        color: _kioskTints[i % _kioskTints.length],
        borderRadius: BorderRadius.circular(18),
        child: InkWell(
          borderRadius: BorderRadius.circular(18),
          onTap: () async {
            await pick(p);
            rootFocus.requestFocus();
          },
          onSecondaryTapDown: caja.feature('stock') ? (d) => stockMenu(p, d.globalPosition) : null,
          child: Padding(
            padding: const EdgeInsets.all(14),
            child: Stack(children: [
              Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text(emoji.isEmpty ? '🛒' : emoji, style: const TextStyle(fontSize: 30)),
                const Spacer(),
                Text(p['name'].toString(), maxLines: 2, overflow: TextOverflow.ellipsis, style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w800, height: 1.15)),
                const SizedBox(height: 6),
                Text(caja.byWeight(p) ? '${money(p['price'] as num)} kg' : money(p['price'] as num), style: const TextStyle(fontSize: 19, fontWeight: FontWeight.w900)),
              ]),
              if (n > 0)
                Positioned(
                  right: 0,
                  top: 0,
                  child: Tooltip(
                    message: 'Sacar uno',
                    child: InkWell(
                      key: ValueKey('menos-${p['id']}'),
                      customBorder: const CircleBorder(),
                      onTap: () {
                        final i = caja.cart.lastIndexWhere((l) => l.productId == p['id']);
                        if (i < 0) return;
                        caja.select(i);
                        lessOrRemove(-1);
                      },
                      child: Container(
                        constraints: const BoxConstraints(minWidth: 32, minHeight: 32),
                        alignment: Alignment.center,
                        padding: const EdgeInsets.symmetric(horizontal: 8),
                        decoration: BoxDecoration(color: dark, borderRadius: BorderRadius.circular(16)),
                        child: Text('$n', style: const TextStyle(color: Colors.white, fontWeight: FontWeight.w900, fontSize: 15)),
                      ),
                    ),
                  ),
                ),
              if (key != null) Positioned(right: 0, bottom: 0, child: Kbd(key)),
              if (noStock)
                const Positioned(left: 44, top: 6, child: Text('Agotado', style: TextStyle(color: red, fontWeight: FontWeight.w800, fontSize: 12))),
            ]),
          ),
        ),
      ),
    );
  }

  Widget _kioskFree() => Material(
        color: bg,
        borderRadius: BorderRadius.circular(18),
        child: InkWell(
          borderRadius: BorderRadius.circular(18),
          onTap: freeAmount,
          child: Container(
            decoration: BoxDecoration(borderRadius: BorderRadius.circular(18), border: Border.all(color: line, width: 2)),
            alignment: Alignment.center,
            child: const Column(mainAxisSize: MainAxisSize.min, children: [
              Icon(Icons.add, color: muted),
              Text('Monto libre', style: TextStyle(color: muted, fontWeight: FontWeight.w800)),
              Text('carga, recarga, varios', style: TextStyle(color: muted, fontSize: 12)),
              SizedBox(height: 4),
              Kbd('F6'),
            ]),
          ),
        ),
      );

  /// Derecha: la venta actual, el total y los dos botones de cobro rápido.
  Widget _kioskTicket() {
    final last = caja.lastSale;
    return Container(
      decoration: const BoxDecoration(color: Colors.white, border: Border(left: BorderSide(color: line))),
      padding: const EdgeInsets.all(16),
      child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        Row(children: [
          const Text('VENTA ACTUAL', style: _th),
          const Spacer(),
          if (caja.held.isNotEmpty)
            TextButton(onPressed: () => dialog((_) => HeldDialog(caja: caja)), child: Text('En espera (${caja.held.length})', style: const TextStyle(color: orange, fontWeight: FontWeight.w700))),
          if (caja.cart.isNotEmpty) TextButton(onPressed: clearTicket, child: const Text('Borrar (Esc)')),
        ]),
        Expanded(
          child: caja.cart.isEmpty
              ? Center(
                  child: last != null && last['claim'] != null
                      ? Column(mainAxisSize: MainAxisSize.min, children: [
                          const Text('Última venta: sumá tus puntos', style: TextStyle(color: muted)),
                          const SizedBox(height: 10),
                          QrImageView(data: (last['claim'] as Map)['url'].toString(), size: 150),
                        ])
                      : const Text('Tocá un producto o usá las teclas 1 a 0.\nEnter cobra en efectivo justo.', textAlign: TextAlign.center, style: TextStyle(color: muted)),
                )
              : ListView.builder(
                  itemCount: caja.cart.length,
                  itemBuilder: (_, i) {
                    final l = caja.cart[i];
                    return InkWell(
                      onTap: () {
                        caja.select(i);
                        rootFocus.requestFocus();
                      },
                      child: Container(
                        color: i == caja.selected ? violetSoft : null,
                        padding: const EdgeInsets.symmetric(vertical: 10, horizontal: 4),
                        decoration: null,
                        child: Row(children: [
                          SizedBox(width: 34, child: Text('${l.quantity}', style: const TextStyle(color: muted, fontWeight: FontWeight.w800, fontSize: 16))),
                          Expanded(child: Text(l.grams != null ? '${l.name} · ${weightLabel(l.grams!)}' : l.name, maxLines: 1, overflow: TextOverflow.ellipsis, style: const TextStyle(fontSize: 16))),
                          Text(money(l.total), style: const TextStyle(fontWeight: FontWeight.w800, fontSize: 16)),
                        ]),
                      ),
                    );
                  },
                ),
        ),
        for (final p in caja.appliedPromos) _sum('🎉 ${p.name}', '-${money(p.amount)}', color: green),
        if (caja.discount > 0) _sum('Descuento', '-${money(caja.discount)}', color: green),
        const Divider(color: line),
        Row(crossAxisAlignment: CrossAxisAlignment.end, children: [
          const Text('Total', style: TextStyle(color: muted, fontSize: 16)),
          const SizedBox(width: 10),
          Expanded(
            child: Align(
              alignment: Alignment.centerRight,
              child: FittedBox(fit: BoxFit.scaleDown, child: Text(money(caja.total), style: const TextStyle(fontSize: 44, fontWeight: FontWeight.w900))),
            ),
          ),
        ]),
        const SizedBox(height: 10),
        Row(children: [
          Expanded(child: _kioskPay('Efectivo', 'justo · Enter', green, caja.cart.isEmpty ? null : () => quickCharge('efectivo'))),
          const SizedBox(width: 10),
          Expanded(child: _kioskPay('Mercado Pago', 'ya pagó con QR', const Color(0xFF009EE3), caja.cart.isEmpty ? null : () => quickCharge('mercadopago'))),
        ]),
        const SizedBox(height: 6),
        TextButton(
          onPressed: caja.cart.isEmpty ? null : charge,
          child: const Row(mainAxisAlignment: MainAxisAlignment.center, children: [
            Flexible(child: Text('Con cuánto paga, transferencia o mixto', overflow: TextOverflow.ellipsis)),
            SizedBox(width: 6),
            Kbd('F2'),
          ]),
        ),
      ]),
    );
  }

  Widget _kioskPay(String title, String sub, Color color, VoidCallback? onTap) => SizedBox(
        height: 72,
        child: FilledButton(
          onPressed: onTap,
          style: FilledButton.styleFrom(backgroundColor: color, padding: const EdgeInsets.symmetric(horizontal: 8), shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(16))),
          child: Column(mainAxisSize: MainAxisSize.min, children: [
            FittedBox(fit: BoxFit.scaleDown, child: Text(title, style: const TextStyle(fontSize: 19, fontWeight: FontWeight.w900))),
            FittedBox(fit: BoxFit.scaleDown, child: Text(sub, style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w600))),
          ]),
        ),
      );

  // ---------------------------------------------------------------- supermercado

  /// Izquierda: la barra para escanear (siempre lista) y el ticket grande, como en la caja de un súper.
  Widget _superTicket() {
    final found = RegExp(r'[A-Za-zñÑ]').hasMatch(_buffer) ? _matches(_buffer) : <Map<String, dynamic>>[];
    return Padding(
      padding: const EdgeInsets.fromLTRB(18, 16, 10, 12),
      child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        Container(
          height: 62,
          padding: const EdgeInsets.symmetric(horizontal: 16),
          decoration: BoxDecoration(
            color: Colors.white,
            borderRadius: BorderRadius.circular(14),
            border: Border.all(color: violet, width: 2),
            boxShadow: const [BoxShadow(color: violetSoft, spreadRadius: 4)],
          ),
          child: Row(children: [
            const Icon(Icons.qr_code_scanner, color: violet, size: 28),
            const SizedBox(width: 12),
            Expanded(
              child: Text(
                _buffer.isEmpty ? 'Escaneá el producto o escribí el nombre…' : _buffer,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(fontSize: 19, color: _buffer.isEmpty ? muted : ink, fontWeight: _buffer.isEmpty ? FontWeight.w400 : FontWeight.w700),
              ),
            ),
            if (mult > 1)
              InkWell(
                onTap: () => setState(() => mult = 1),
                child: Container(
                  padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
                  decoration: BoxDecoration(color: yellow, borderRadius: BorderRadius.circular(10)),
                  child: Text('$mult ×', style: const TextStyle(fontSize: 18, fontWeight: FontWeight.w900)),
                ),
              ),
          ]),
        ),
        if (found.isNotEmpty) ...[
          const SizedBox(height: 8),
          Wrap(spacing: 8, runSpacing: 8, children: [
            for (final (i, p) in found.indexed)
              ActionChip(
                backgroundColor: i == 0 ? violetSoft : Colors.white,
                label: Text('${p['name']} · ${money(p['price'] as num)}${caja.byWeight(p) ? ' el kg' : ''}${i == 0 ? '   ↵' : ''}'),
                onPressed: () async {
                  setState(() => _buffer = '');
                  await pick(p);
                  rootFocus.requestFocus();
                },
              ),
          ]),
        ],
        const SizedBox(height: 12),
        Expanded(
          child: Container(
            decoration: BoxDecoration(color: Colors.white, borderRadius: BorderRadius.circular(16), border: Border.all(color: line)),
            clipBehavior: Clip.antiAlias,
            child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 10),
                decoration: const BoxDecoration(border: Border(bottom: BorderSide(color: line))),
                child: const Row(children: [
                  SizedBox(width: 74, child: Text('CANT.', style: _th)),
                  Expanded(child: Text('PRODUCTO', style: _th)),
                  SizedBox(width: 130, child: Text('PRECIO', style: _th)),
                  SizedBox(width: 110, child: Text('TOTAL', textAlign: TextAlign.right, style: _th)),
                  SizedBox(width: 44),
                ]),
              ),
              Expanded(
                child: caja.cart.isEmpty
                    ? Center(
                        child: Column(mainAxisSize: MainAxisSize.min, children: [
                          const Icon(Icons.qr_code_scanner, size: 54, color: line),
                          const SizedBox(height: 10),
                          const Text('Pasá el primer producto por el lector', style: TextStyle(fontSize: 18, fontWeight: FontWeight.w700)),
                          const SizedBox(height: 4),
                          Text('Para llevar varios: escribí la cantidad, tocá × y pasalo una vez.${caja.held.isNotEmpty ? '\nHay ${caja.held.length} ticket(s) en espera (F11).' : ''}',
                              textAlign: TextAlign.center, style: const TextStyle(color: muted)),
                        ]),
                      )
                    : ListView.builder(itemCount: caja.cart.length, itemBuilder: (_, i) => _superRow(i)),
              ),
            ]),
          ),
        ),
      ]),
    );
  }

  static const _th = TextStyle(fontSize: 12, fontWeight: FontWeight.w700, color: muted, letterSpacing: .5);

  Widget _superRow(int i) {
    final l = caja.cart[i];
    final on = i == caja.selected;
    final left = l.productId != null ? caja.stockLeft(l.productId!) : null;
    final product = l.productId == null ? null : caja.products.where((p) => p['id'] == l.productId).firstOrNull;
    final promo = product != null ? caja.promoNow(product) : null;
    return InkWell(
      onTap: () {
        caja.select(i);
        rootFocus.requestFocus();
      },
      child: Container(
        constraints: const BoxConstraints(minHeight: 58),
        padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 8),
        decoration: BoxDecoration(
          color: on ? const Color(0xFFFFFBEA) : null,
          border: Border(left: BorderSide(color: on ? yellow : Colors.transparent, width: 4), bottom: const BorderSide(color: Color(0xFFF1EDF7))),
        ),
        child: Row(children: [
          SizedBox(
            width: 70,
            child: Text(l.grams != null ? (l.grams! / 1000).toStringAsFixed(3).replaceAll('.', ',') : '${l.quantity}',
                style: const TextStyle(fontSize: 19, fontWeight: FontWeight.w800)),
          ),
          Expanded(
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Wrap(crossAxisAlignment: WrapCrossAlignment.center, spacing: 6, children: [
                Text(l.name, style: const TextStyle(fontSize: 17, fontWeight: FontWeight.w600)),
                if (l.grams != null) _tag('por kg', violetSoft, violetDark),
                if (promo != null) _tag(promo, greenSoft, const Color(0xFF0B6B45)),
                if (left != null && left <= 3) _tag(left <= 0 ? 'sin stock' : 'quedan $left', const Color(0xFFFFF4E5), orange),
              ]),
              if (l.grams != null)
                Text('${weightLabel(l.grams!)} · ${money(l.unitPrice)} el kg', style: const TextStyle(color: muted, fontSize: 13))
              else if (on && caja.cart.length > 1)
                const Text('Recién pasado · + y − cambian la cantidad', style: TextStyle(color: muted, fontSize: 13)),
            ]),
          ),
          SizedBox(
            width: 130,
            child: Text(l.grams != null ? weightLabel(l.grams!) : '${money(l.unit)}${l.quantity > 1 ? ' c/u' : ''}', style: const TextStyle(color: muted, fontSize: 15)),
          ),
          SizedBox(width: 110, child: Text(money(l.total), textAlign: TextAlign.right, style: const TextStyle(fontSize: 17, fontWeight: FontWeight.w800))),
          SizedBox(
            width: 44,
            child: IconButton(
              tooltip: 'Quitar (Supr)',
              visualDensity: VisualDensity.compact,
              icon: const Icon(Icons.close, size: 20, color: muted),
              onPressed: () {
                caja.select(i);
                lessOrRemove(0);
              },
            ),
          ),
        ]),
      ),
    );
  }

  Widget _tag(String text, Color bg, Color fg) => Container(
        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 2),
        decoration: BoxDecoration(color: bg, borderRadius: BorderRadius.circular(20)),
        child: Text(text, style: TextStyle(color: fg, fontSize: 11.5, fontWeight: FontWeight.w700)),
      );

  /// Lo que no tiene código de barras (fruta, pan, bolsa): primero lo que se vende por peso, después lo más vendido sin código.
  List<Map<String, dynamic>> get _noCode {
    final out = <Map<String, dynamic>>[];
    for (final p in [...caja.products.where(caja.byWeight), ...caja.favorites, ...caja.products]) {
      final code = (p['barcode'] ?? '').toString().trim();
      if ((caja.byWeight(p) || code.isEmpty) && !out.any((x) => x['id'] == p['id'])) out.add(p);
      if (out.length == 6) break;
    }
    return out;
  }

  static const _superTints = [Color(0xFFFFE9B8), Color(0xFFE3F7E9), Color(0xFFFFD9C9), Color(0xFFD7F0FF), Color(0xFFEDE4FF), Color(0xFFFFF0F5)];

  /// Derecha: el total grande, lo que no tiene código, el teclado y COBRAR.
  Widget _superPanel() {
    final items = caja.cart.fold<int>(0, (a, l) => a + (l.grams != null ? 1 : l.quantity));
    final saved = caja.promoDiscount + caja.discount + caja.pointsDiscount;
    final noCode = _noCode;
    return Container(
      decoration: const BoxDecoration(color: Colors.white, border: Border(left: BorderSide(color: line))),
      padding: const EdgeInsets.all(16),
      child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        Container(
          padding: const EdgeInsets.fromLTRB(20, 14, 20, 14),
          decoration: BoxDecoration(color: dark, borderRadius: BorderRadius.circular(18)),
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            const Text('Total a cobrar', style: TextStyle(color: Color(0xFFC9C2DA))),
            FittedBox(fit: BoxFit.scaleDown, child: Text(money(caja.total), style: const TextStyle(color: Colors.white, fontSize: 46, fontWeight: FontWeight.w900, height: 1.1))),
            Row(children: [
              Expanded(
                child: Text('$items artículo${items == 1 ? '' : 's'} · ${caja.cart.length} línea${caja.cart.length == 1 ? '' : 's'}',
                    maxLines: 1, overflow: TextOverflow.ellipsis, style: const TextStyle(color: Color(0xFFC9C2DA))),
              ),
              if (saved > 0)
                Flexible(
                  child: Text('Ahorró ${money(saved)}',
                      maxLines: 1, overflow: TextOverflow.ellipsis, textAlign: TextAlign.right, style: const TextStyle(color: Color(0xFF6EE7B7), fontWeight: FontWeight.w700)),
                ),
            ]),
          ]),
        ),
        Expanded(
          child: SingleChildScrollView(
            child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
              if (lowStock != null) ...[
                const SizedBox(height: 10),
                Container(
                  padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 9),
                  decoration: BoxDecoration(color: const Color(0xFFFFF4E5), border: Border.all(color: const Color(0xFFFAD7A0)), borderRadius: BorderRadius.circular(12)),
                  child: Row(children: [
                    const Icon(Icons.warning_amber_rounded, color: orange, size: 20),
                    const SizedBox(width: 8),
                    Expanded(child: Text(lowStock!, style: const TextStyle(color: orange, fontWeight: FontWeight.w700))),
                    InkWell(onTap: () => setState(() => lowStock = null), child: const Icon(Icons.close, size: 18, color: orange)),
                  ]),
                ),
              ],
              if (noCode.isNotEmpty) ...[
                const SizedBox(height: 12),
                const Text('SIN CÓDIGO (FRUTA, PAN, BOLSA)', style: _th),
                const SizedBox(height: 6),
                GridView.count(
                  crossAxisCount: 3,
                  shrinkWrap: true,
                  physics: const NeverScrollableScrollPhysics(),
                  mainAxisSpacing: 8,
                  crossAxisSpacing: 8,
                  childAspectRatio: 2.4,
                  children: [
                    for (final (i, p) in noCode.indexed)
                      Material(
                        color: _superTints[i % _superTints.length],
                        borderRadius: BorderRadius.circular(12),
                        child: InkWell(
                          borderRadius: BorderRadius.circular(12),
                          onTap: () async {
                            await pick(p);
                            rootFocus.requestFocus();
                          },
                          child: Padding(
                            padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
                            child: Column(crossAxisAlignment: CrossAxisAlignment.start, mainAxisAlignment: MainAxisAlignment.center, children: [
                              Text(p['name'].toString(), maxLines: 1, overflow: TextOverflow.ellipsis, style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 13.5)),
                              Text(caja.byWeight(p) ? 'por kg' : money(p['price'] as num), style: const TextStyle(color: muted, fontSize: 12)),
                            ]),
                          ),
                        ),
                      ),
                  ],
                ),
              ],
              const SizedBox(height: 12),
              const Text('CANTIDAD', style: _th),
              const SizedBox(height: 6),
              GridView.count(
                crossAxisCount: 4,
                shrinkWrap: true,
                physics: const NeverScrollableScrollPhysics(),
                mainAxisSpacing: 8,
                crossAxisSpacing: 8,
                childAspectRatio: 2.1,
                children: [
                  for (final k in ['7', '8', '9', '×', '4', '5', '6', '⌫', '1', '2', '3', '0'])
                    Material(
                      key: ValueKey('tecla-$k'),
                      color: k == '×' || k == '⌫' ? violetSoft : bg,
                      borderRadius: BorderRadius.circular(12),
                      child: InkWell(
                        borderRadius: BorderRadius.circular(12),
                        onTap: () => k == '×' ? multiply() : typeKey(k),
                        child: Center(
                          child: k == '⌫'
                              ? const Icon(Icons.backspace_outlined, color: violetDark, size: 22)
                              : Text(k == '×' ? '× Mult.' : k, style: TextStyle(fontSize: k == '×' ? 15 : 19, fontWeight: FontWeight.w800, color: k == '×' ? violetDark : ink)),
                        ),
                      ),
                    ),
                ],
              ),
            ]),
          ),
        ),
        if (caja.held.isNotEmpty)
          TextButton.icon(
            onPressed: () => dialog((_) => HeldDialog(caja: caja)),
            icon: const Icon(Icons.pause_circle_outline, size: 18, color: orange),
            label: Text('En espera (${caja.held.length})', style: const TextStyle(color: orange, fontWeight: FontWeight.w700)),
          )
        else
          const SizedBox(height: 6),
        SizedBox(
          height: 70,
          child: FilledButton(
            onPressed: caja.cart.isEmpty ? null : charge,
            style: FilledButton.styleFrom(backgroundColor: green, shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(16))),
            child: const Row(mainAxisAlignment: MainAxisAlignment.center, children: [
              Text('Cobrar', style: TextStyle(fontSize: 24, fontWeight: FontWeight.w900)),
              SizedBox(width: 10),
              Kbd('F2', light: true),
            ]),
          ),
        ),
      ]),
    );
  }

  Widget _payButton(String id, String label) {
    final icon = switch (id) { 'efectivo' => '💵', 'mercadopago' => '📱', 'transferencia' => '🏦', 'debito' => '💳', 'credito' => '💳', _ => '💰' };
    final short = switch (id) { 'mercadopago' => 'Mercado Pago', 'transferencia' => 'Transferencia', _ => label };
    return OutlinedButton(
      onPressed: caja.cart.isEmpty ? null : () => charge(method: id),
      style: OutlinedButton.styleFrom(
        padding: const EdgeInsets.symmetric(vertical: 8, horizontal: 6),
        minimumSize: const Size(0, 40),
        side: const BorderSide(color: line, width: 1.5),
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
      ),
      child: FittedBox(
        fit: BoxFit.scaleDown,
        child: Row(mainAxisSize: MainAxisSize.min, children: [
          Text(icon, style: const TextStyle(fontSize: 16)),
          const SizedBox(width: 6),
          Text(short, maxLines: 1, style: const TextStyle(fontWeight: FontWeight.w800, fontSize: 13, color: ink)),
        ]),
      ),
    );
  }

  Widget _qtyButton(IconData icon, VoidCallback onTap) => InkWell(
        onTap: onTap,
        borderRadius: BorderRadius.circular(8),
        child: Container(
          width: 28,
          height: 28,
          decoration: BoxDecoration(border: Border.all(color: line), borderRadius: BorderRadius.circular(8), color: Colors.white),
          child: Icon(icon, size: 16),
        ),
      );

  Widget _tableAction(String icon, String label, String key, VoidCallback? onTap, {bool highlight = false}) => Material(
        color: highlight ? const Color(0xFFFFF4E5) : Colors.white,
        borderRadius: BorderRadius.circular(12),
        child: InkWell(
          borderRadius: BorderRadius.circular(12),
          onTap: onTap,
          child: Container(
            padding: const EdgeInsets.symmetric(vertical: 8),
            decoration: BoxDecoration(borderRadius: BorderRadius.circular(12), border: Border.all(color: highlight ? const Color(0xFFF59E0B) : line)),
            child: Column(children: [
              Text(icon, style: const TextStyle(fontSize: 16)),
              Text(label, style: TextStyle(fontWeight: FontWeight.w700, fontSize: 13, color: onTap == null ? muted : ink)),
              if (key.isNotEmpty) Text(key, style: const TextStyle(color: muted, fontSize: 10)),
            ]),
          ),
        ),
      );

  Widget _sum(String a, String b, {Color? color}) => Padding(
        padding: const EdgeInsets.symmetric(vertical: 2),
        child: Row(children: [Text(a, style: const TextStyle(color: muted)), const Spacer(), Text(b, style: TextStyle(color: color, fontWeight: FontWeight.w600))]),
      );

  Widget _shortcuts() {
    // supermercado: una sola fila con lo que se usa en la caja de un súper (las demás teclas siguen andando)
    final items = caja.isShop
        ? <(String, String, VoidCallback)>[
            ('F2', 'Cobrar', charge),
            ('F3', 'Buscar', () => searchFocus.requestFocus()),
            ('F8', 'Cambio', exchange),
            if (caja.feature('customers')) ('Ctrl+K', 'Cliente', customerLookup),
            ('F7', 'Descuento', discount),
            ('F11', 'En espera', holdOrResume),
            ('F9', 'Ventas · reimprimir', sales),
            ('Ctrl+E', 'Retiro', cashMovement),
            ('F10', 'Cerrar caja', closeShift),
            ('Supr', 'Quitar', () => lessOrRemove(0)),
          ]
        : caja.isKiosk
        ? <(String, String, VoidCallback)>[
            ('Enter', 'Efectivo justo', () => quickCharge('efectivo')),
            ('F2', 'Cobrar', charge),
            ('F3', 'Buscar', () => searchFocus.requestFocus()),
            ('1…0', 'Más vendidos', () {}),
            ('+ / -', 'Cantidad', () {
              if (!_blocked()) caja.changeQty(1);
            }),
            ('F6', 'Monto libre', freeAmount),
            ('F11', 'En espera', holdOrResume),
            ('F9', 'Ventas', sales),
            ('F10', 'Cerrar caja', closeShift),
          ]
        : caja.isSuper
        ? <(String, String, VoidCallback)>[
            ('F2', 'Cobrar', charge),
            ('*', 'Multiplicar', multiply),
            ('Supr', 'Quitar', () => lessOrRemove(0)),
            ('F11', 'En espera', holdOrResume),
            ('F6', 'Monto libre', freeAmount),
            ('F7', 'Descuento', discount),
            ('F9', 'Ventas · devolución', sales),
            ('Ctrl+E', 'Retiro', cashMovement),
            ('F10', 'Cerrar caja', closeShift),
          ]
        : <(String, String, VoidCallback)>[
      ('F2', 'Cobrar', charge),
      ('F3', 'Buscar', () => searchFocus.requestFocus()),
      if (caja.pointsPayEnabled) ('F4', 'Puntos', pointsPay),
      ('F5', 'Aclaración', editNote),
      ('F11', 'En espera', holdOrResume),
      ('F1', 'Teléfono', phoneOrder),
      ('F6', 'Monto libre', freeAmount),
      ('F7', 'Descuento', discount),
      ('F8', 'Reimprimir', reprint),
      ('F9', 'Ventas', sales),
      ('Ctrl+E', 'Retiro/Ingreso', cashMovement),
      if (caja.feature('customers')) ('Ctrl+K', 'Cliente', customerLookup),
      if (caja.feature('report')) ('Ctrl+R', 'Resumen', dayReport),
      if (caja.tables.isNotEmpty) ('Ctrl+S', caja.table == null && !salon ? 'Salón' : 'Mostrador', toggleSalon),
      ('F10', 'Cerrar caja', closeShift),
      ('+ / -', 'Cantidad', () {
        if (!_blocked()) caja.changeQty(1);
      }),
      ('Supr', 'Quitar', () => lessOrRemove(0)),
    ];
    return Container(
      color: Colors.white,
      padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 6),
      child: Row(children: [
        Expanded(
          child: Wrap(children: [
            for (final it in items)
              TextButton(
                onPressed: it.$3,
                style: TextButton.styleFrom(padding: const EdgeInsets.symmetric(horizontal: 7), visualDensity: VisualDensity.compact),
                child: Row(mainAxisSize: MainAxisSize.min, children: [Kbd(it.$1), const SizedBox(width: 5), Text(it.$2, style: const TextStyle(color: ink))]),
              ),
          ]),
        ),
        IconButton(tooltip: 'Cambiar cajero', onPressed: caja.logout, icon: const Icon(Icons.logout, size: 20, color: violet)),
      ]),
    );
  }
}

// ---------------------------------------------------------------- pesar

/// Producto por peso: el cajero escribe lo que marcó la balanza (en gramos o en kilos con coma).
/// Con una etiqueta de balanza (código que empieza con 2) no hace falta: el peso viene en el código.
class WeightDialog extends StatefulWidget {
  const WeightDialog({super.key, required this.product});
  final Map<String, dynamic> product;
  @override
  State<WeightDialog> createState() => _WeightDialogState();

  /// "350" -> 350 g; "0,350" o "1,2" -> kilos; "2" -> 2 kg.
  static int? parse(String text) {
    final t = text.trim().toLowerCase().replaceAll('kg', '').replaceAll('g', '').trim();
    if (t.isEmpty) return null;
    if (t.contains(',') || t.contains('.')) {
      final kg = double.tryParse(t.replaceAll(',', '.'));
      return kg == null ? null : (kg * 1000).round();
    }
    final n = int.tryParse(t);
    if (n == null) return null;
    return n <= 50 ? n * 1000 : n;
  }
}

class _WeightDialogState extends State<WeightDialog> {
  final ctrl = TextEditingController();

  @override
  void dispose() {
    ctrl.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final g = WeightDialog.parse(ctrl.text);
    final ok = g != null && g > 0 && g <= 50000;
    final perKg = (widget.product['price'] as num).toDouble();
    void done() {
      if (ok) Navigator.pop(context, g);
    }

    return AlertDialog(
      title: Text('Pesar: ${widget.product['name']}'),
      content: SizedBox(
        width: 380,
        child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text('${money(perKg)} el kg', style: const TextStyle(color: muted)),
          const SizedBox(height: 12),
          TextField(
            controller: ctrl,
            autofocus: true,
            keyboardType: const TextInputType.numberWithOptions(decimal: true),
            style: const TextStyle(fontSize: 26, fontWeight: FontWeight.w800),
            decoration: const InputDecoration(hintText: '0,350', suffixText: 'kg o gramos'),
            onChanged: (_) => setState(() {}),
            onSubmitted: (_) => done(),
          ),
          const SizedBox(height: 10),
          Wrap(spacing: 8, children: [
            for (final q in [250, 500, 1000]) ActionChip(label: Text(weightLabel(q)), onPressed: () => Navigator.pop(context, q)),
          ]),
          const SizedBox(height: 12),
          Text(ok ? '${weightLabel(g)} = ${money((perKg * g / 1000 * 100).round() / 100)}' : 'Escribí el peso que marcó la balanza.',
              style: TextStyle(fontSize: 18, fontWeight: FontWeight.w800, color: ok ? ink : muted)),
        ]),
      ),
      actions: [
        TextButton(onPressed: () => Navigator.pop(context), child: const Text('Cancelar')),
        FilledButton(onPressed: ok ? done : null, child: const Text('Agregar')),
      ],
    );
  }
}

// ---------------------------------------------------------------- cobrar

class ChargeDialog extends StatefulWidget {
  const ChargeDialog({super.key, required this.caja, this.amount, this.title = 'Cobrar', this.initialMethod});
  final Caja caja;
  /// el medio que tocó en el ticket (efectivo, Mercado Pago...): la ventana abre directo en ese
  final String? initialMethod;
  final double? amount; // una parte de la mesa (si no, el ticket entero)
  final String title;
  @override
  State<ChargeDialog> createState() => _ChargeDialogState();
}

/// Cobro: un medio (Alt+1 a Alt+3) o mixto (Alt+4: parte en efectivo y parte con Mercado Pago o transferencia).
/// Devuelve (medio, con cuánto paga en efectivo, pagos del mixto, propina).
class _ChargeDialogState extends State<ChargeDialog> {
  late String method = widget.initialMethod ?? 'efectivo';
  final paid = TextEditingController();
  final mix = {for (final m in ['efectivo', 'mercadopago', 'transferencia']) m: TextEditingController()};
  final tipOther = TextEditingController();
  String tipMode = ''; // '' | '10' | '15' | 'otro'
  String? error;

  double get base => widget.amount ?? widget.caja.total;
  double get tip => switch (tipMode) {
        '10' => (base * .10).roundToDouble(),
        '15' => (base * .15).roundToDouble(),
        'otro' => parseMoney(tipOther.text) ?? 0,
        _ => 0,
      };
  /// Lo que paga el cliente (con la propina).
  double get total => base + tip;
  double? get paidWith => parseMoney(paid.text);
  double part(String m) => parseMoney(mix[m]!.text) ?? 0;
  double get mixSum => mix.keys.fold(0.0, (a, m) => a + part(m));
  double get cashPart => method == 'mixto' ? part('efectivo') : total;

  void confirm() {
    if (method == 'mixto') {
      final parts = [for (final m in mix.keys) if (part(m) > 0) {'method': m, 'amount': double.parse(part(m).toStringAsFixed(2))}];
      if (parts.length < 2) {
        setState(() => error = 'En el pago mixto poné al menos dos medios.');
        return;
      }
      if ((mixSum - total).abs() > 0.009) {
        setState(() => error = mixSum < total ? 'Falta ${money(total - mixSum)}.' : 'Sobra ${money(mixSum - total)}.');
        return;
      }
      final cash = part('efectivo');
      if (cash > 0 && paidWith != null && paidWith! < cash) {
        setState(() => error = 'El efectivo recibido es menor que la parte en efectivo.');
        return;
      }
      Navigator.pop(context, ('mixto', cash > 0 ? paidWith : null, parts, tip));
      return;
    }
    if (method == 'efectivo' && paidWith != null && paidWith! < total) {
      setState(() => error = 'El efectivo recibido es menor que el total.');
      return;
    }
    Navigator.pop(context, (method, method == 'efectivo' ? paidWith : null, null, tip));
  }

  /// Completa lo que falta en el medio tocado (lo más común: "lo que falta, con Mercado Pago").
  void fillRest(String m) {
    final others = mix.keys.where((k) => k != m).fold(0.0, (a, k) => a + part(k));
    final rest = total - others;
    if (rest > 0) setState(() => mix[m]!.text = _plain(rest));
  }

  static String _plain(double v) => v.toStringAsFixed(v == v.roundToDouble() ? 0 : 2).replaceAll('.', ',');

  /// Billetes para cobrar rápido con un toque.
  List<double> get bills {
    final base = cashPart;
    if (base <= 0) return [];
    final out = <double>{base};
    for (final b in [1000.0, 2000.0, 5000.0, 10000.0, 20000.0]) {
      final up = (base / b).ceil() * b;
      if (up > base) out.add(up);
    }
    return out.take(5).toList();
  }

  void _setMethod(String m) => setState(() {
        method = m;
        error = null;
      });

  @override
  Widget build(BuildContext context) {
    final change = paidWith == null ? null : paidWith! - cashPart;
    final options = [...widget.caja.methods, {'id': 'mixto', 'label': 'Mixto'}];
    final showCash = method == 'efectivo' || (method == 'mixto' && part('efectivo') > 0);
    return CallbackShortcuts(
      bindings: {
        const SingleActivator(LogicalKeyboardKey.f2): confirm,
        const SingleActivator(LogicalKeyboardKey.digit1, alt: true): () => _setMethod('efectivo'),
        const SingleActivator(LogicalKeyboardKey.digit2, alt: true): () => _setMethod('mercadopago'),
        const SingleActivator(LogicalKeyboardKey.digit3, alt: true): () => _setMethod('transferencia'),
        const SingleActivator(LogicalKeyboardKey.digit4, alt: true): () => _setMethod('mixto'),
        for (var i = 0; i < 5; i++)
          SingleActivator(LogicalKeyboardKey(LogicalKeyboardKey.digit1.keyId + i), control: true): () {
            if (i < bills.length) setState(() => paid.text = _plain(bills[i]));
          },
      },
      child: AlertDialog(
        title: Row(children: [Text(widget.title), const Spacer(), Text(money(total), style: const TextStyle(fontSize: 30, fontWeight: FontWeight.w900))]),
        content: SizedBox(
          width: 600,
          child: SingleChildScrollView(
            child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.stretch, children: [
              Row(children: [
                for (final (i, m) in options.indexed)
                  Expanded(
                    child: Padding(
                      padding: EdgeInsets.only(right: i < options.length - 1 ? 10 : 0),
                      child: InkWell(
                        borderRadius: BorderRadius.circular(14),
                        onTap: () => _setMethod(m['id'] as String),
                        child: Container(
                          padding: const EdgeInsets.symmetric(vertical: 16),
                          decoration: BoxDecoration(
                            color: method == m['id'] ? violetSoft : Colors.white,
                            borderRadius: BorderRadius.circular(14),
                            border: Border.all(color: method == m['id'] ? violet : line, width: 2),
                          ),
                          child: Column(children: [
                            Icon(switch (m['id']) { 'efectivo' => Icons.payments_outlined, 'mercadopago' => Icons.qr_code_2, 'mixto' => Icons.call_split, _ => Icons.account_balance_outlined },
                                color: violet),
                            const SizedBox(height: 6),
                            Text(m['label'].toString(), style: const TextStyle(fontWeight: FontWeight.w700)),
                            Text('Alt+${i + 1}', style: const TextStyle(color: muted, fontSize: 12)),
                          ]),
                        ),
                      ),
                    ),
                  ),
              ]),
              if (widget.caja.feature('tips')) ...[
              const SizedBox(height: 14),
              Row(children: [
                const Text('Propina', style: TextStyle(fontWeight: FontWeight.w700)),
                const SizedBox(width: 10),
                Flexible(
                  child: FittedBox(
                    fit: BoxFit.scaleDown,
                    child: SegmentedButton<String>(
                      showSelectedIcon: false,
                      style: const ButtonStyle(visualDensity: VisualDensity.compact),
                      segments: [
                        const ButtonSegment(value: '', label: Text('Sin')),
                        ButtonSegment(value: '10', label: Text('10% · ${money((base * .10).roundToDouble())}')),
                        ButtonSegment(value: '15', label: Text('15% · ${money((base * .15).roundToDouble())}')),
                        const ButtonSegment(value: 'otro', label: Text('Otro')),
                      ],
                      selected: {tipMode},
                      onSelectionChanged: (v) => setState(() {
                        tipMode = v.first;
                        error = null;
                      }),
                    ),
                  ),
                ),
                if (tipMode == 'otro') ...[
                  const SizedBox(width: 10),
                  Expanded(child: MoneyField(controller: tipOther, autofocus: false, onChanged: (_) => setState(() {}))),
                ],
              ]),
              if (tip > 0) Padding(padding: const EdgeInsets.only(top: 4), child: Text('Va aparte en el cierre, para repartirla.', style: const TextStyle(color: muted, fontSize: 12))),
              ],
              const SizedBox(height: 14),
              if (method == 'mixto') ...[
                for (final m in mix.keys)
                  Padding(
                    padding: const EdgeInsets.only(bottom: 8),
                    child: Row(children: [
                      SizedBox(width: 130, child: Text(_methodLabel(m), style: const TextStyle(fontWeight: FontWeight.w700))),
                      Expanded(child: MoneyField(controller: mix[m]!, autofocus: m == 'efectivo', onSubmit: confirm, onChanged: (_) => setState(() => error = null))),
                      const SizedBox(width: 8),
                      TextButton(onPressed: () => fillRest(m), child: const Text('Lo que falta')),
                    ]),
                  ),
                Text(
                  (mixSum - total).abs() < 0.01 ? '✓ Suma justo el total' : (mixSum < total ? 'Falta ${money(total - mixSum)}' : 'Sobra ${money(mixSum - total)}'),
                  style: TextStyle(fontWeight: FontWeight.w700, color: (mixSum - total).abs() < 0.01 ? green : orange),
                ),
                const SizedBox(height: 10),
              ],
              if (showCash) ...[
                MoneyField(
                    controller: paid,
                    autofocus: method == 'efectivo',
                    label: method == 'mixto' ? 'Con cuánto paga la parte en efectivo (opcional)' : 'Con cuánto paga (opcional)',
                    onSubmit: confirm,
                    onChanged: (_) => setState(() => error = null)),
                const SizedBox(height: 10),
                Row(children: [
                  for (final (i, b) in bills.indexed)
                    Expanded(
                      child: Padding(
                        padding: EdgeInsets.only(right: i < bills.length - 1 ? 8 : 0),
                        child: OutlinedButton(
                          style: OutlinedButton.styleFrom(padding: const EdgeInsets.symmetric(vertical: 14)),
                          onPressed: () => setState(() => paid.text = _plain(b)),
                          child: Column(children: [
                            Text(b == cashPart ? 'Justo' : money(b), style: const TextStyle(fontWeight: FontWeight.w800, fontSize: 16)),
                            Text('Ctrl+${i + 1}', style: const TextStyle(color: muted, fontSize: 11)),
                          ]),
                        ),
                      ),
                    ),
                ]),
                const SizedBox(height: 14),
                Container(
                  padding: const EdgeInsets.all(16),
                  decoration: BoxDecoration(color: change != null && change >= 0 ? greenSoft : bg, borderRadius: BorderRadius.circular(14)),
                  child: Row(children: [
                    const Text('Vuelto', style: TextStyle(fontSize: 20, fontWeight: FontWeight.w700)),
                    const Spacer(),
                    Text(change == null ? '—' : money(change < 0 ? 0 : change), style: const TextStyle(fontSize: 44, fontWeight: FontWeight.w900, color: green)),
                  ]),
                ),
              ] else if (method != 'mixto')
                Container(
                  padding: const EdgeInsets.all(16),
                  decoration: BoxDecoration(color: bg, borderRadius: BorderRadius.circular(14)),
                  child: Text(
                      method == 'mercadopago'
                          ? 'Cobrale con tu QR o posnet de Mercado Pago y confirmá cuando veas el pago acreditado.'
                          : 'Confirmá cuando veas la transferencia en tu cuenta.',
                      style: const TextStyle(color: muted)),
                ),
              if (error != null) Padding(padding: const EdgeInsets.only(top: 10), child: Text(error!, style: const TextStyle(color: red))),
            ]),
          ),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(context), child: const Text('Volver (Esc)')),
          FilledButton(
            autofocus: method != 'efectivo' && method != 'mixto',
            onPressed: confirm,
            style: FilledButton.styleFrom(backgroundColor: green),
            child: const Text('Confirmar venta (Enter)'),
          ),
        ],
      ),
    );
  }
}

class SaleDoneDialog extends StatelessWidget {
  const SaleDoneDialog({super.key, required this.caja});
  final Caja caja;

  @override
  Widget build(BuildContext context) => ListenableBuilder(
        listenable: caja,
        builder: (context, _) {
          final s = caja.lastSale!;
          final claim = (s['claim'] as Map?)?.cast<String, dynamic>();
          final paid = (s['paid_with'] as num?)?.toDouble();
          final total = (s['total'] as num).toDouble();
          final cashPart = ((s['cash_part'] as num?) ?? total).toDouble();
          final call = callLabel(s);
          return AlertDialog(
            content: SizedBox(
              width: 560,
              child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Expanded(
                  child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
                    const Icon(Icons.check_circle, color: green, size: 46),
                    const SizedBox(height: 10),
                    Text(s['number'] != null ? 'Venta #${s['number']} lista' : 'Venta guardada', style: const TextStyle(fontSize: 24, fontWeight: FontWeight.w800)),
                    if (call.isNotEmpty) Text(call, style: const TextStyle(fontSize: 30, fontWeight: FontWeight.w900, color: violetDark)),
                    const SizedBox(height: 6),
                    Text('Total ${money(total)}', style: const TextStyle(fontSize: 18)),
                    if (paid != null) ...[
                      const SizedBox(height: 14),
                      const Text('Vuelto', style: TextStyle(color: muted)),
                      Text(money(paid - cashPart), style: const TextStyle(fontSize: 56, fontWeight: FontWeight.w900, color: green)),
                    ],
                    if (s['pending'] == true) ...[
                      const SizedBox(height: 14),
                      const Text('Sin internet: la venta quedó guardada en la compu y se sube sola. El QR de puntos aparece cuando se suba (F8 para reimprimir).',
                          style: TextStyle(color: muted)),
                    ],
                  ]),
                ),
                if (claim != null) ...[
                  const SizedBox(width: 20),
                  Container(
                    padding: const EdgeInsets.all(14),
                    decoration: BoxDecoration(color: violetSoft, borderRadius: BorderRadius.circular(16)),
                    child: Column(mainAxisSize: MainAxisSize.min, children: [
                      Text('+${s['points']} Puntos Trappi', style: const TextStyle(fontWeight: FontWeight.w800, color: violetDark, fontSize: 16)),
                      const SizedBox(height: 8),
                      Container(color: Colors.white, padding: const EdgeInsets.all(8), child: QrImageView(data: claim['url'].toString(), size: 180)),
                      const SizedBox(height: 8),
                      Text(claim['code'].toString(), style: const TextStyle(fontWeight: FontWeight.w800, letterSpacing: 2)),
                      const Text('El cliente lo escanea con el celular', style: TextStyle(color: muted, fontSize: 12)),
                    ]),
                  ),
                ],
              ]),
            ),
            actions: [
              TextButton(
                onPressed: () async {
                  final err = await printTicket(caja, s);
                  if (context.mounted) toast(context, err ?? 'Ticket impreso.', error: err != null);
                },
                child: const Text('Imprimir ticket'),
              ),
              if (caja.isShop)
                TextButton(
                  onPressed: () async {
                    final err = await printTicket(caja, s, gift: true);
                    if (context.mounted) toast(context, err ?? 'Ticket de regalo impreso (sin precios).', error: err != null);
                  },
                  child: const Text('🎁 Ticket de regalo'),
                ),
              FilledButton(autofocus: true, onPressed: () => Navigator.pop(context), child: const Text('Nueva venta (Enter)')),
            ],
          );
        },
      );
}

// ---------------------------------------------------------------- pagar con Puntos Trappi (F4)

/// La caja pide el pago y muestra el código; el cliente escanea el QR del mostrador (o el de esta pantalla),
/// pone el código y confirma desde su celular. Acá se espera la confirmación.
class PointsPayDialog extends StatefulWidget {
  const PointsPayDialog({super.key, required this.caja});
  final Caja caja;
  @override
  State<PointsPayDialog> createState() => _PointsPayDialogState();
}

class _PointsPayDialogState extends State<PointsPayDialog> {
  Map<String, dynamic>? req;
  String? error;
  Timer? _poll;
  Timer? _tick;
  bool _closing = false;

  @override
  void initState() {
    super.initState();
    start();
  }

  @override
  void dispose() {
    _poll?.cancel();
    _tick?.cancel();
    // si el cliente ya confirmó, sus puntos ya se descontaron: el descuento queda en el ticket aunque se cierre la ventana
    final r = req;
    if (r != null && r['status'] == 'pending' && !_closing) {
      widget.caja.cancelPointsPay(r['id'] as int).catchError((_) {});  // se cerró sin cancelar: que no quede esperando
    }
    if (r != null && r['status'] == 'confirmed') {
      final caja = widget.caja;
      Future.microtask(() {
        if (caja.pointsPayment?['id'] != r['id']) caja.applyPointsPay(r);
      });
    }
    super.dispose();
  }

  Future<void> start() async {
    setState(() {
      req = null;
      error = null;
    });
    try {
      final r = await widget.caja.startPointsPay();
      if (!mounted) return;
      setState(() => req = r);
      _poll?.cancel();
      _poll = Timer.periodic(const Duration(seconds: 2), (_) => check());
      _tick?.cancel();
      _tick = Timer.periodic(const Duration(seconds: 1), (_) {
        if (mounted) setState(() {});
      });
    } on ApiError catch (e) {
      if (mounted) setState(() => error = e.offline ? 'Sin internet no se puede pagar con puntos.' : e.message);
    }
  }

  Future<void> check() async {
    final r = req;
    if (r == null || r['status'] != 'pending') return;
    try {
      final s = await widget.caja.pointsPayStatus(r['id'] as int);
      if (!mounted || _closing) return;
      setState(() => req = s);
      if (s['status'] != 'pending') {
        _poll?.cancel();
        _tick?.cancel();
      }
    } on ApiError {
      // sin internet un rato: se reintenta en el próximo tick
    }
  }

  int get secondsLeft {
    final exp = DateTime.tryParse((req?['expires_at'] ?? '').toString());
    if (exp == null) return 0;
    return exp.difference(DateTime.now().toUtc()).inSeconds.clamp(0, 999);
  }

  Future<void> close() async {
    _closing = true;
    final r = req;
    if (r != null && r['status'] == 'confirmed') {
      if (mounted) Navigator.pop(context, r);
      return;
    }
    if (r != null && r['status'] == 'pending') {
      try {
        await widget.caja.cancelPointsPay(r['id'] as int);
      } on ApiError {
        // vence solo a los 3 minutos
      }
    }
    if (mounted) Navigator.pop(context);
  }

  @override
  Widget build(BuildContext context) {
    final r = req;
    final status = r?['status'];
    final url = widget.caja.counterUrl;
    Widget body;
    if (error != null) {
      body = Text(error!, style: const TextStyle(color: red, fontSize: 16));
    } else if (r == null) {
      body = const Padding(padding: EdgeInsets.all(30), child: Center(child: CircularProgressIndicator()));
    } else if (status == 'confirmed') {
      body = Column(mainAxisSize: MainAxisSize.min, children: [
        const Icon(Icons.check_circle, color: green, size: 56),
        const SizedBox(height: 10),
        Text('${r['customer'] ?? 'El cliente'} usó ${r['points']} puntos', style: const TextStyle(fontSize: 22, fontWeight: FontWeight.w800)),
        const SizedBox(height: 6),
        Text('-${money(r['discount'] as num)}', style: const TextStyle(fontSize: 40, fontWeight: FontWeight.w900, color: violet)),
        const SizedBox(height: 6),
        Text('Ahora cobrale ${money(((r['amount'] as num) - (r['discount'] as num)))}', style: const TextStyle(fontSize: 18)),
      ]);
    } else if (status == 'pending') {
      body = Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Expanded(
          child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text('Ticket de ${money(r['amount'] as num)}', style: const TextStyle(fontSize: 18)),
            const SizedBox(height: 16),
            const Text('El cliente escanea el QR del mostrador y pone este código:', style: TextStyle(color: muted)),
            const SizedBox(height: 8),
            Container(
              padding: const EdgeInsets.symmetric(horizontal: 22, vertical: 12),
              decoration: BoxDecoration(color: violetSoft, borderRadius: BorderRadius.circular(16)),
              child: Text(r['code'].toString(), style: const TextStyle(fontSize: 56, fontWeight: FontWeight.w900, letterSpacing: 14, color: violetDark)),
            ),
            const SizedBox(height: 14),
            Row(children: [
              const SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2)),
              const SizedBox(width: 10),
              Text('Esperando que confirme… ${secondsLeft ~/ 60}:${(secondsLeft % 60).toString().padLeft(2, '0')}', style: const TextStyle(color: muted)),
            ]),
          ]),
        ),
        if (url != null) ...[
          const SizedBox(width: 18),
          Column(mainAxisSize: MainAxisSize.min, children: [
            Container(
              padding: const EdgeInsets.all(8),
              decoration: BoxDecoration(border: Border.all(color: line), borderRadius: BorderRadius.circular(12)),
              child: QrImageView(data: url, size: 170),
            ),
            const SizedBox(height: 6),
            const Text('o que escanee este', style: TextStyle(color: muted, fontSize: 12)),
          ]),
        ],
      ]);
    } else {
      body = Text(
          switch (status) {
            'expired' => 'El código venció sin que el cliente confirme.',
            'cancelled' => 'El pago con puntos se canceló.',
            _ => 'El pago con puntos no se completó.',
          },
          style: const TextStyle(fontSize: 16));
    }
    // Esc o tocar afuera pasan por close(): si el código seguía esperando se cancela, y si ya confirmó se aplica
    return PopScope(
      canPop: false,
      onPopInvokedWithResult: (didPop, _) {
        if (!didPop && !_closing) close();
      },
      child: AlertDialog(
        title: const Row(children: [Text('⭐', style: TextStyle(fontSize: 22)), SizedBox(width: 8), Text('Pagar con Puntos Trappi')]),
        content: SizedBox(width: 600, child: body),
        actions: [
          if (status == 'confirmed')
            FilledButton(autofocus: true, onPressed: () => Navigator.pop(context, r), child: const Text('Aplicar al ticket (Enter)'))
          else ...[
            TextButton(onPressed: close, child: const Text('Cancelar (Esc)')),
            if (error != null || (status != null && status != 'pending')) FilledButton(onPressed: start, child: const Text('Pedir otro código')),
          ],
        ],
      ),
    );
  }
}

// ---------------------------------------------------------------- monto libre y descuento

class FreeAmountDialog extends StatefulWidget {
  const FreeAmountDialog({super.key});
  @override
  State<FreeAmountDialog> createState() => _FreeAmountDialogState();
}

class _FreeAmountDialogState extends State<FreeAmountDialog> {
  final amount = TextEditingController();
  final name = TextEditingController();

  void go() {
    final v = parseMoney(amount.text);
    if (v == null || v <= 0) return;
    Navigator.pop(context, (name.text, v));
  }

  @override
  Widget build(BuildContext context) => AlertDialog(
        title: const Text('Monto libre'),
        content: SizedBox(
          width: 400,
          child: Column(mainAxisSize: MainAxisSize.min, children: [
            MoneyField(controller: amount, label: 'Importe', onSubmit: go),
            const SizedBox(height: 12),
            TextField(controller: name, decoration: const InputDecoration(labelText: 'Detalle (opcional)'), onSubmitted: (_) => go()),
          ]),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(context), child: const Text('Cancelar')),
          FilledButton(onPressed: go, child: const Text('Agregar')),
        ],
      );
}

class DiscountDialog extends StatefulWidget {
  const DiscountDialog({super.key, required this.subtotal, required this.current});
  final double subtotal;
  final double current;
  @override
  State<DiscountDialog> createState() => _DiscountDialogState();
}

class _DiscountDialogState extends State<DiscountDialog> {
  bool percent = true;
  final value = TextEditingController();

  double get amount {
    final v = parseMoney(value.text) ?? 0;
    final a = percent ? widget.subtotal * v.clamp(0, 100) / 100 : v;
    return double.parse(a.clamp(0, widget.subtotal).toStringAsFixed(2));
  }

  @override
  Widget build(BuildContext context) => AlertDialog(
        title: const Text('Descuento'),
        content: SizedBox(
          width: 400,
          child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.stretch, children: [
            SegmentedButton<bool>(
              segments: const [ButtonSegment(value: true, label: Text('Porcentaje %')), ButtonSegment(value: false, label: Text('Importe \$'))],
              selected: {percent},
              onSelectionChanged: (s) => setState(() => percent = s.first),
            ),
            const SizedBox(height: 14),
            TextField(
              controller: value,
              autofocus: true,
              style: const TextStyle(fontSize: 26, fontWeight: FontWeight.w800),
              inputFormatters: [FilteringTextInputFormatter.allow(RegExp(r'[0-9.,]'))],
              decoration: InputDecoration(suffixText: percent ? '%' : null, prefixText: percent ? null : '\$ '),
              onChanged: (_) => setState(() {}),
              onSubmitted: (_) => Navigator.pop(context, amount),
            ),
            const SizedBox(height: 10),
            Text('Descuento: ${money(amount)}  ·  Queda ${money(widget.subtotal - amount)}', style: const TextStyle(color: muted)),
          ]),
        ),
        actions: [
          if (widget.current > 0) TextButton(onPressed: () => Navigator.pop(context, 0.0), child: const Text('Quitar descuento')),
          TextButton(onPressed: () => Navigator.pop(context), child: const Text('Cancelar')),
          FilledButton(onPressed: () => Navigator.pop(context, amount), child: const Text('Aplicar')),
        ],
      );
}

// ---------------------------------------------------------------- ventas (F9)

class SalesDialog extends StatefulWidget {
  const SalesDialog({super.key, required this.caja, required this.mayReprint});
  final Caja caja;
  final Future<bool> Function(Object key) mayReprint;
  @override
  State<SalesDialog> createState() => _SalesDialogState();
}

class _SalesDialogState extends State<SalesDialog> {
  List<Map<String, dynamic>>? sales;
  String? error;

  @override
  void initState() {
    super.initState();
    load();
  }

  Future<void> load() async {
    await widget.caja.sync();
    try {
      final r = await widget.caja.api.recentSales();
      if (mounted) setState(() => sales = ((r['sales'] as List?) ?? []).cast<Map>().map((m) => m.cast<String, dynamic>()).toList());
    } on ApiError catch (e) {
      if (mounted) setState(() => error = e.offline ? 'Sin internet: solo se ven las ventas guardadas en la compu.' : e.message);
    }
  }

  String names(Map<String, dynamic> s) => ((s['items'] as List?) ?? []).cast<Map>().map((i) => '${i['quantity']}× ${i['name'] ?? 'Producto'}').join(', ');

  Future<void> voidSale(Map<String, dynamic> s) async {
    final caja = widget.caja;
    final token = caja.isOwner ? caja.api.cashierToken : await askOwner(context, caja, 'Anular la venta #${s['number']}');
    if (token == null || !mounted) return;
    final ok = await showDialog<bool>(
      context: context,
      builder: (c) => AlertDialog(
        title: Text('¿Anular la venta #${s['number']}?'),
        content: Text('${money(s['total'] as num)} · ${names(s)}\n\nSi tenía QR de puntos sin usar, el QR deja de valer.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('No')),
          FilledButton(style: FilledButton.styleFrom(backgroundColor: red), onPressed: () => Navigator.pop(c, true), child: const Text('Anular')),
        ],
      ),
    );
    if (ok != true) return;
    try {
      await caja.api.voidSale(s['id'] as int, asToken: token);
      await caja.reloadShift();
      await load();
      if (mounted) toast(context, 'Venta anulada.');
    } on ApiError catch (e) {
      if (mounted) toast(context, e.message, error: true);
    }
  }

  @override
  Widget build(BuildContext context) {
    final caja = widget.caja;
    final cashierNames = {for (final c in caja.cashiers) c['id']: c['name']};
    return AlertDialog(
      title: Row(children: [
        const Text('Ventas'),
        const Spacer(),
        IconButton(onPressed: () {
          setState(() => sales = null);
          load();
        }, icon: const Icon(Icons.refresh)),
      ]),
      content: SizedBox(
        width: 820,
        height: 520,
        child: ListView(children: [
          if (caja.rejected.isNotEmpty) ...[
            Row(children: [
              const Text('No se pudieron registrar', style: TextStyle(fontWeight: FontWeight.w800, color: red)),
              const Spacer(),
              TextButton(onPressed: () async {
                await caja.dismissRejected();
                setState(() {});
              }, child: const Text('Ya las revisé')),
            ]),
            for (final r in caja.rejected)
              ListTile(
                dense: true,
                leading: const Icon(Icons.error_outline, color: red),
                title: Text(r['error'].toString()),
                subtitle: Text('Venta del ${(r['sale'] as Map?)?['sold_at'] ?? ''}'),
              ),
            const Divider(),
          ],
          if (caja.local.pending.isNotEmpty) ...[
            Text('Por subir (${caja.local.pending.length})', style: const TextStyle(fontWeight: FontWeight.w800)),
            for (final p in caja.local.pending)
              ListTile(
                dense: true,
                leading: const Icon(Icons.cloud_upload_outlined, color: muted),
                title: Text('${((p['items'] as List?) ?? []).length} productos · ${_methodLabel(p['payment_method'])}'),
                subtitle: Text(p['sold_at'].toString()),
              ),
            const Divider(),
          ],
          if (error != null) Padding(padding: const EdgeInsets.all(12), child: Text(error!, style: const TextStyle(color: muted))),
          if (sales == null && error == null) const Padding(padding: EdgeInsets.all(30), child: Center(child: CircularProgressIndicator())),
          for (final s in sales ?? <Map<String, dynamic>>[])
            ListTile(
              leading: CircleAvatar(
                backgroundColor: s['voided'] == true ? const Color(0xFFFFE4E1) : violetSoft,
                child: Text('${s['number']}', style: TextStyle(fontSize: 13, color: s['voided'] == true ? red : violet, fontWeight: FontWeight.w700)),
              ),
              title: Text(names(s), maxLines: 1, overflow: TextOverflow.ellipsis,
                  style: TextStyle(decoration: s['voided'] == true ? TextDecoration.lineThrough : null)),
              subtitle: Text([
                _time(s['sold_at']),
                if (callLabel(s).isNotEmpty) callLabel(s),
                s['payment_method'] == 'mixto'
                    ? ((s['payments'] as List?) ?? []).cast<Map>().map((p) => '${_methodLabel(p['method'])} ${money(p['amount'] as num)}').join(' + ')
                    : _methodLabel(s['payment_method']),
                if (cashierNames[s['cashier_id']] != null) cashierNames[s['cashier_id']].toString(),
                if (s['claim'] != null) (s['claim']['claimed'] == true ? 'puntos sumados' : '${s['points']} pts sin usar'),
                if (s['voided'] == true) 'ANULADA',
              ].join(' · ')),
              trailing: Row(mainAxisSize: MainAxisSize.min, children: [
                Text(money(s['total'] as num), style: const TextStyle(fontWeight: FontWeight.w800, fontSize: 16)),
                const SizedBox(width: 8),
                IconButton(
                  tooltip: 'Reimprimir',
                  icon: const Icon(Icons.print_outlined),
                  onPressed: () async {
                    if (!await widget.mayReprint(s['client_uuid'] ?? s['id'])) return;
                    final err = await printTicket(caja, {...s, 'cashier_name': cashierNames[s['cashier_id']]});
                    if (context.mounted) toast(context, err ?? 'Ticket reimpreso.', error: err != null);
                  },
                ),
                if (s['voided'] != true)
                  IconButton(tooltip: 'Anular (dueño)', icon: const Icon(Icons.block, color: red), onPressed: () => voidSale(s)),
              ]),
            ),
        ]),
      ),
      actions: [FilledButton(onPressed: () => Navigator.pop(context), child: const Text('Cerrar (Esc)'))],
    );
  }
}

String _methodLabel(Object? m) => switch (m) {
      'efectivo' => 'Efectivo',
      'mercadopago' => 'Mercado Pago',
      'transferencia' => 'Transferencia',
      'mixto' => 'Mixto',
      _ => (m ?? '').toString(),
    };

String _time(Object? iso) {
  final d = DateTime.tryParse((iso ?? '').toString())?.toLocal();
  if (d == null) return '';
  String two(int v) => v.toString().padLeft(2, '0');
  return '${two(d.day)}/${two(d.month)} ${two(d.hour)}:${two(d.minute)}';
}

// ---------------------------------------------------------------- cerrar caja (F10)

class CloseShiftDialog extends StatefulWidget {
  const CloseShiftDialog({super.key, required this.caja});
  final Caja caja;
  @override
  State<CloseShiftDialog> createState() => _CloseShiftDialogState();
}

class _CloseShiftDialogState extends State<CloseShiftDialog> {
  final counted = TextEditingController();
  late final bills = {for (final b in widget.caja.bills) b: TextEditingController()};
  final coins = TextEditingController();
  bool byBills = true; // arqueo: cuántos billetes de cada uno (la caja suma sola)
  String? error;
  bool busy = false;

  int count(int b) => int.tryParse(bills[b]!.text.trim()) ?? 0;
  double get billsTotal => bills.keys.fold(0.0, (a, b) => a + b * count(b)) + (parseMoney(coins.text) ?? 0);
  double? get value => byBills ? billsTotal : parseMoney(counted.text);

  Future<void> go() async {
    final v = value;
    if (v == null || v < 0 || (byBills && bills.keys.every((b) => count(b) == 0) && (parseMoney(coins.text) ?? 0) == 0 && !(await _zeroOk()))) {
      if (v == null || v < 0) setState(() => error = 'Contá el efectivo del cajón y ponelo acá.');
      return;
    }
    final caja = widget.caja;
    if (!mounted) return;
    final token = caja.isOwner ? caja.api.cashierToken : await askOwner(context, caja, 'Cerrar la caja');
    if (token == null) return;
    setState(() => busy = true);
    try {
      final summary = await caja.closeShift(v,
          asToken: token, bills: byBills ? {for (final b in bills.keys) if (count(b) > 0) '$b': count(b), 'monedas': parseMoney(coins.text) ?? 0} : null);
      if (mounted) Navigator.pop(context, summary);
    } on ApiError catch (e) {
      if (mounted) setState(() => error = e.offline ? 'Hace falta internet para cerrar la caja.' : e.message);
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }

  Future<bool> _zeroOk() async =>
      await showDialog<bool>(
        context: context,
        builder: (c) => AlertDialog(
          title: const Text('¿El cajón está vacío?'),
          content: const Text('No cargaste ningún billete. Si de verdad no hay efectivo, seguí.'),
          actions: [
            TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Volver')),
            FilledButton(onPressed: () => Navigator.pop(c, true), child: const Text('Sí, está vacío')),
          ],
        ),
      ) ==
      true;

  @override
  Widget build(BuildContext context) {
    final s = widget.caja.shift!;
    final by = ((s['by_method'] as Map?) ?? {}).cast<String, dynamic>();
    final expected = ((s['expected_cash'] as num?) ?? 0).toDouble();
    final v = value;
    final diff = v == null ? null : v - expected;
    return AlertDialog(
      title: const Text('Cerrar la caja'),
      content: SizedBox(
        width: 720,
        child: SingleChildScrollView(
          child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Expanded(
              child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.stretch, children: [
                _kv('Ventas', '${s['sales']}'),
                for (final m in by.values) _kv('  ${m['label']} (${m['count']})', money(m['total'] as num)),
                _kv('Total vendido', money(s['total'] as num), bold: true),
                const Divider(),
                _kv('Fondo inicial', money(s['opening_cash'] as num)),
                _kv('+ Ventas en efectivo', money(((by['efectivo'] as Map?)?['total'] as num?) ?? 0)),
                if (((s['cash_in'] as num?) ?? 0) > 0) _kv('+ Ingresos', money(s['cash_in'] as num)),
                if (((s['cash_out'] as num?) ?? 0) > 0) _kv('- Retiros', money(s['cash_out'] as num)),
                _kv('Efectivo que debería haber', money(expected), bold: true),
                const SizedBox(height: 14),
                Container(
                  padding: const EdgeInsets.all(14),
                  decoration: BoxDecoration(color: diff == null ? bg : (diff.abs() < 0.01 ? greenSoft : const Color(0xFFFFF4E5)), borderRadius: BorderRadius.circular(12)),
                  child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                    Text('Contado: ${v == null ? '—' : money(v)}', style: const TextStyle(fontSize: 20, fontWeight: FontWeight.w800)),
                    if (diff != null)
                      Text(diff.abs() < 0.01 ? 'Cierra justa' : (diff > 0 ? 'Sobran ${money(diff)}' : 'Faltan ${money(-diff)}'),
                          style: TextStyle(fontWeight: FontWeight.w700, color: diff.abs() < 0.01 ? green : orange)),
                  ]),
                ),
                if (error != null) Padding(padding: const EdgeInsets.only(top: 10), child: Text(error!, style: const TextStyle(color: red))),
              ]),
            ),
            const SizedBox(width: 20),
            SizedBox(
              width: 312,
              child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.stretch, children: [
                SegmentedButton<bool>(
                  segments: const [ButtonSegment(value: true, label: Text('Por billetes')), ButtonSegment(value: false, label: Text('Total'))],
                  selected: {byBills},
                  onSelectionChanged: (v) => setState(() => byBills = v.first),
                ),
                const SizedBox(height: 10),
                if (byBills) ...[
                  Wrap(spacing: 12, runSpacing: 6, children: [
                    for (final b in bills.keys)
                      SizedBox(
                        width: 150,
                        child: Row(children: [
                          SizedBox(width: 74, child: Text(money(b), style: const TextStyle(fontWeight: FontWeight.w700))),
                          const Text('× '),
                          Expanded(
                            child: TextField(
                              controller: bills[b],
                              autofocus: b == bills.keys.first,
                              keyboardType: TextInputType.number,
                              inputFormatters: [FilteringTextInputFormatter.digitsOnly],
                              textAlign: TextAlign.center,
                              decoration: const InputDecoration(isDense: true, hintText: '0'),
                              onChanged: (_) => setState(() => error = null),
                              onSubmitted: (_) => FocusScope.of(context).nextFocus(),
                            ),
                          ),
                        ]),
                      ),
                  ]),
                  const SizedBox(height: 8),
                  Row(children: [
                    const SizedBox(width: 90, child: Text('Monedas', style: TextStyle(fontWeight: FontWeight.w700))),
                    Expanded(child: MoneyField(controller: coins, autofocus: false, onSubmit: go, onChanged: (_) => setState(() {}))),
                  ]),
                ] else
                  MoneyField(controller: counted, label: 'Efectivo contado en el cajón', onSubmit: go, onChanged: (_) => setState(() => error = null)),
              ]),
            ),
          ]),
        ),
      ),
      actions: [
        TextButton(onPressed: () => Navigator.pop(context), child: const Text('Cancelar')),
        FilledButton(onPressed: busy ? null : go, child: const Text('Cerrar caja')),
      ],
    );
  }
}

Widget _kv(String a, String b, {bool bold = false}) => Padding(
      padding: const EdgeInsets.symmetric(vertical: 3),
      child: Row(children: [
        Expanded(child: Text(a, overflow: TextOverflow.ellipsis, style: TextStyle(color: bold ? ink : muted, fontWeight: bold ? FontWeight.w700 : null))),
        const SizedBox(width: 8),
        Text(b, style: TextStyle(fontWeight: bold ? FontWeight.w800 : FontWeight.w600)),
      ]),
    );

class ShiftResultDialog extends StatelessWidget {
  const ShiftResultDialog({super.key, required this.caja, required this.summary});
  final Caja caja;
  final Map<String, dynamic> summary;
  @override
  Widget build(BuildContext context) {
    final diff = (summary['difference'] as num?)?.toDouble() ?? 0;
    return AlertDialog(
      title: const Text('Caja cerrada'),
      content: SizedBox(
        width: 440,
        child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          _kv('Total vendido', money(summary['total'] as num), bold: true),
          _kv('Ventas', '${summary['sales']}'),
          _kv('Efectivo esperado', money(summary['expected_cash'] as num)),
          _kv('Efectivo contado', money((summary['counted_cash'] as num?) ?? 0)),
          const SizedBox(height: 8),
          Container(
            padding: const EdgeInsets.all(14),
            decoration: BoxDecoration(color: diff.abs() < 0.01 ? greenSoft : const Color(0xFFFFF4E5), borderRadius: BorderRadius.circular(12)),
            child: Text(
              diff.abs() < 0.01 ? 'La caja cierra justa.' : (diff > 0 ? 'Sobran ${money(diff)}.' : 'Faltan ${money(-diff)}.'),
              style: const TextStyle(fontSize: 18, fontWeight: FontWeight.w800),
            ),
          ),
          const SizedBox(height: 10),
          if (((summary['cash_out'] as num?) ?? 0) > 0 || ((summary['cash_in'] as num?) ?? 0) > 0)
            Text('Retiros ${money((summary['cash_out'] as num?) ?? 0)} · Ingresos ${money((summary['cash_in'] as num?) ?? 0)}', style: const TextStyle(color: muted)),
          if (((summary['voided'] as num?) ?? 0) > 0) Text('Anuladas: ${summary['voided']} (${money((summary['voided_total'] as num?) ?? 0)})', style: const TextStyle(color: muted)),
          Text('Puntos Trappi entregados: ${summary['points']} en ${summary['qr_total']} QR (${summary['qr_claimed']} ya usados).', style: const TextStyle(color: muted)),
        ]),
      ),
      actions: [
        TextButton.icon(
          icon: const Icon(Icons.print_outlined),
          label: const Text('Imprimir cierre'),
          onPressed: () async {
            final err = await printClose(caja, summary);
            if (context.mounted) toast(context, err ?? 'Cierre impreso.', error: err != null);
          },
        ),
        FilledButton(autofocus: true, onPressed: () => Navigator.pop(context), child: const Text('Listo')),
      ],
    );
  }
}

// ---------------------------------------------------------------- configuración (F12)

class SettingsDialog extends StatefulWidget {
  const SettingsDialog({super.key, required this.caja});
  final Caja caja;
  @override
  State<SettingsDialog> createState() => _SettingsDialogState();
}

class _SettingsDialogState extends State<SettingsDialog> {
  List<Printer>? printers;
  String? error;

  @override
  void initState() {
    super.initState();
    Printing.listPrinters().then((p) {
      if (mounted) setState(() => printers = p);
    }).catchError((Object e) {
      if (mounted) setState(() => error = 'No se pudieron leer las impresoras: $e');
    });
  }

  @override
  Widget build(BuildContext context) {
    final caja = widget.caja;
    final current = (caja.local.config['printer'] as Map?)?['url'] as String?;
    final paper = (caja.local.config['paper'] as int?) ?? 80;
    return AlertDialog(
      title: const Text('Configuración'),
      content: SizedBox(
        width: 560,
        child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          const Text('Impresora de tickets', style: TextStyle(fontWeight: FontWeight.w800)),
          const SizedBox(height: 8),
          if (printers == null && error == null) const LinearProgressIndicator(),
          if (error != null) Text(error!, style: const TextStyle(color: red)),
          if (printers != null)
            DropdownButtonFormField<String?>(
              initialValue: printers!.any((p) => p.url == current) ? current : null,
              decoration: const InputDecoration(labelText: 'Impresora'),
              items: [
                const DropdownMenuItem<String?>(value: null, child: Text('Sin impresora')),
                for (final p in printers!) DropdownMenuItem<String?>(value: p.url, child: Text(p.name + (p.isDefault ? ' (predeterminada)' : ''))),
              ],
              onChanged: (v) async {
                final p = printers!.where((x) => x.url == v).firstOrNull;
                await caja.setPrinter(p?.url, p?.name, paper);
                setState(() {});
              },
            ),
          const SizedBox(height: 10),
          SegmentedButton<int>(
            segments: const [ButtonSegment(value: 58, label: Text('Papel 58 mm')), ButtonSegment(value: 80, label: Text('Papel 80 mm'))],
            selected: {paper},
            onSelectionChanged: (s) async {
              final p = (caja.local.config['printer'] as Map?)?.cast<String, dynamic>();
              await caja.setPrinter(p?['url'] as String?, p?['name'] as String?, s.first);
              setState(() {});
            },
          ),
          const SizedBox(height: 12),
          const Text('Márgenes del ticket', style: TextStyle(fontWeight: FontWeight.w700)),
          const Text('Si en el papel se cortan los importes o los bordes, probá con +2 mm y reimprimí la prueba.', style: TextStyle(color: muted, fontSize: 12)),
          const SizedBox(height: 6),
          SegmentedButton<int>(
            segments: const [ButtonSegment(value: 0, label: Text('Normales')), ButtonSegment(value: 2, label: Text('+2 mm')), ButtonSegment(value: 4, label: Text('+4 mm'))],
            selected: {(caja.local.config['margin_extra'] as int?) ?? 0},
            onSelectionChanged: (s) async {
              await caja.setTicketMargin(s.first);
              setState(() {});
            },
          ),
          const SizedBox(height: 8),
          Align(
            alignment: Alignment.centerLeft,
            child: TextButton.icon(
              icon: const Icon(Icons.print_outlined),
              label: const Text('Imprimir ticket de prueba'),
              onPressed: () async {
                final err = await printTicket(caja, {
                  'number': 0,
                  'sold_at': DateTime.now().toUtc().toIso8601String(),
                  'lines': [
                    {'name': 'Ticket de prueba (revisá que se vea entero el importe de la derecha)', 'quantity': 1, 'total': 123456.78},
                    {'name': 'Producto con un nombre bastante largo', 'quantity': 12, 'total': 9876543.21},
                  ],
                  'total': 9999999.99,
                  'payment_method': 'efectivo',
                });
                if (context.mounted) toast(context, err ?? 'Listo: si salió el ticket, la impresora está bien.', error: err != null);
              },
            ),
          ),
          const Divider(height: 28),
          const Text('Comanda para la cocina', style: TextStyle(fontWeight: FontWeight.w800)),
          const Text('Al cobrar, la cocina recibe lo que tiene que preparar (con las opciones y aclaraciones, sin precios).', style: TextStyle(color: muted, fontSize: 12)),
          const SizedBox(height: 6),
          SegmentedButton<String>(
            segments: const [
              ButtonSegment(value: 'off', label: Text('No')),
              ButtonSegment(value: 'print', label: Text('Imprimir')),
              ButtonSegment(value: 'board', label: Text('Tablero')),
              ButtonSegment(value: 'both', label: Text('Las dos')),
            ],
            selected: {caja.kitchenMode},
            onSelectionChanged: (v) async {
              await caja.setKitchen(mode: v.first);
              setState(() {});
            },
          ),
          const Text('Tablero: aparece en Comandas del panel (en la PC o tablet de la cocina), junto con los pedidos online.', style: TextStyle(color: muted, fontSize: 12)),
          if (printers != null && (caja.kitchenMode == 'print' || caja.kitchenMode == 'both')) ...[
            const SizedBox(height: 8),
            DropdownButtonFormField<String?>(
              initialValue: printers!.any((p) => p.url == (caja.local.config['kitchen_printer'] as Map?)?['url'])
                  ? ((caja.local.config['kitchen_printer'] as Map?)?['url'] as String?)
                  : null,
              decoration: const InputDecoration(labelText: 'Impresora de la cocina'),
              items: [
                const DropdownMenuItem<String?>(value: null, child: Text('La misma de los tickets')),
                for (final p in printers!) DropdownMenuItem<String?>(value: p.url, child: Text(p.name)),
              ],
              onChanged: (v) async {
                final p = printers!.where((x) => x.url == v).firstOrNull;
                await caja.setKitchen(printer: p == null ? null : {'url': p.url, 'name': p.name}, clearPrinter: p == null);
                setState(() {});
              },
            ),
          ],
          const SizedBox(height: 10),
          Row(children: [
            const Text('Cada venta arranca como', style: TextStyle(fontWeight: FontWeight.w700)),
            const SizedBox(width: 10),
            SegmentedButton<String>(
              segments: const [ButtonSegment(value: '', label: Text('Sin marcar')), ButtonSegment(value: 'aca', label: Text('Acá')), ButtonSegment(value: 'llevar', label: Text('Llevar'))],
              selected: {caja.defaultService},
              onSelectionChanged: (v) async {
                await caja.setKitchen(service: v.first);
                setState(() {});
              },
            ),
          ]),
          const Divider(height: 28),
          Text('Comercio: ${caja.store['name'] ?? ''}', style: const TextStyle(fontWeight: FontWeight.w700)),
          Text('Servidor: $apiBase', style: const TextStyle(color: muted, fontSize: 12)),
          const SizedBox(height: 10),
          Wrap(spacing: 10, runSpacing: 10, children: [
            OutlinedButton.icon(
              icon: const Icon(Icons.sync),
              label: const Text('Actualizar menú'),
              onPressed: () async {
                await caja.refresh();
                if (context.mounted) toast(context, caja.online ? 'Menú actualizado.' : 'Sin internet: se usa el último menú guardado.');
              },
            ),
            OutlinedButton.icon(
              icon: const Icon(Icons.link_off),
              label: const Text('Desvincular esta compu'),
              onPressed: () async {
                if (caja.pendingCount > 0) {
                  toast(context, 'Hay ventas sin subir. Conectate a internet antes de desvincular.', error: true);
                  return;
                }
                final t = await askOwner(context, caja, 'Desvincular esta compu');
                if (t == null) return;
                if (context.mounted) Navigator.pop(context);
                await caja.unlink();
              },
            ),
            OutlinedButton.icon(
              icon: const Icon(Icons.power_settings_new, color: red),
              label: const Text('Salir del programa'),
              onPressed: () async {
                final t = await askOwner(context, caja, 'Salir de Trappi Caja');
                if (t != null) await windowManager.destroy();
              },
            ),
          ]),
        ]),
      ),
      actions: [FilledButton(onPressed: () => Navigator.pop(context), child: const Text('Cerrar'))],
    );
  }
}

// ---------------------------------------------------------------- opciones del producto (gustos, punto, extras)

/// Las mismas opciones del menú online. Devuelve (opciones elegidas, aclaración, cantidad).
class OptionsDialog extends StatefulWidget {
  const OptionsDialog({super.key, required this.product, required this.groups, this.shop = false, this.returning = false});
  final Map<String, dynamic> product;
  final List<Map<String, dynamic>> groups;
  /// tiendas: talle y color (sin aclaraciones para la cocina); [returning]: es lo que el cliente devuelve en un cambio
  final bool shop, returning;
  @override
  State<OptionsDialog> createState() => _OptionsDialogState();
}

class _OptionsDialogState extends State<OptionsDialog> {
  final picked = <int, Set<int>>{}; // grupo -> opciones
  final note = TextEditingController();
  int qty = 1;
  String? error;

  List<Map<String, dynamic>> opts(Map<String, dynamic> g) => ((g['options'] as List?) ?? []).cast<Map>().map((o) => o.cast<String, dynamic>()).toList();
  int maxOf(Map<String, dynamic> g) => ((g['max'] as num?) ?? 1).toInt();
  int minOf(Map<String, dynamic> g) {
    final m = ((g['min'] as num?) ?? 0).toInt();
    return g['required'] == true && m < 1 ? 1 : m;
  }

  @override
  void initState() {
    super.initState();
    // un grupo obligatorio con una sola opción ya queda elegido
    for (final g in widget.groups) {
      final o = opts(g);
      if (minOf(g) >= 1 && o.length == 1) picked[g['id'] as int] = {o.first['id'] as int};
    }
  }

  void toggle(Map<String, dynamic> g, int id) {
    final set = picked.putIfAbsent(g['id'] as int, () => <int>{});
    setState(() {
      error = null;
      if (set.contains(id)) {
        set.remove(id);
      } else if (maxOf(g) == 1) {
        set
          ..clear()
          ..add(id);
      } else if (maxOf(g) == 0 || set.length < maxOf(g)) {
        set.add(id);
      }
    });
  }

  /// "M · Blanco": lo elegido, para el botón de tiendas.
  String get _chosen => [
        for (final g in widget.groups)
          for (final o in opts(g))
            if (picked[g['id']]?.contains(o['id']) == true) o['name'].toString()
      ].join(' · ');

  double get extras => [
        for (final g in widget.groups)
          for (final o in opts(g))
            if (picked[g['id']]?.contains(o['id']) == true) ((o['price'] as num?) ?? 0).toDouble()
      ].fold(0.0, (a, b) => a + b);

  void go() {
    for (final g in widget.groups) {
      if ((picked[g['id']]?.length ?? 0) < minOf(g)) {
        setState(() => error = 'Elegí ${minOf(g) == 1 ? 'una opción' : '${minOf(g)} opciones'} en "${g['name']}".');
        return;
      }
    }
    final mods = [
      for (final g in widget.groups)
        for (final o in opts(g))
          if (picked[g['id']]?.contains(o['id']) == true) o
    ];
    Navigator.pop(context, (mods, note.text.trim(), qty));
  }

  @override
  Widget build(BuildContext context) {
    final price = ((widget.product['price'] as num?) ?? 0).toDouble();
    return CallbackShortcuts(
      bindings: {
        const SingleActivator(LogicalKeyboardKey.enter): go,
        const SingleActivator(LogicalKeyboardKey.numpadEnter): go,
        const SingleActivator(LogicalKeyboardKey.add): () => setState(() => qty = (qty + 1).clamp(1, 99)),
        const SingleActivator(LogicalKeyboardKey.numpadAdd): () => setState(() => qty = (qty + 1).clamp(1, 99)),
        const SingleActivator(LogicalKeyboardKey.minus): () => setState(() => qty = (qty - 1).clamp(1, 99)),
        const SingleActivator(LogicalKeyboardKey.numpadSubtract): () => setState(() => qty = (qty - 1).clamp(1, 99)),
      },
      child: AlertDialog(
        title: Row(children: [
          Expanded(child: Text(widget.returning ? 'Devuelve: ${widget.product['name']}' : widget.product['name'].toString())),
          Text(money((price + extras) * qty), style: const TextStyle(fontSize: 26, fontWeight: FontWeight.w900, color: violet)),
        ]),
        content: SizedBox(
          width: 640,
          child: SingleChildScrollView(
            child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.stretch, children: [
              for (final g in widget.groups) ...[
                Row(children: [
                  Text(g['name'].toString(), style: const TextStyle(fontWeight: FontWeight.w800, fontSize: 16)),
                  const SizedBox(width: 8),
                  Text(
                      minOf(g) >= 1
                          ? 'Obligatorio${maxOf(g) > 1 ? ' · hasta ${maxOf(g)}' : ''}'
                          : (maxOf(g) == 1 ? 'Opcional · una' : 'Opcional${maxOf(g) > 1 ? ' · hasta ${maxOf(g)}' : ''}'),
                      style: TextStyle(color: minOf(g) >= 1 ? orange : muted, fontSize: 12, fontWeight: FontWeight.w600)),
                ]),
                const SizedBox(height: 8),
                Wrap(spacing: 8, runSpacing: 8, children: [
                  for (final o in opts(g))
                    ChoiceChip(
                      label: Text('${o['name']}${((o['price'] as num?) ?? 0) > 0 ? '  +${money(o['price'] as num)}' : ''}', style: const TextStyle(fontSize: 15, fontWeight: FontWeight.w600)),
                      selected: picked[g['id']]?.contains(o['id']) == true,
                      onSelected: (_) => toggle(g, o['id'] as int),
                      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 10),
                    ),
                ]),
                const SizedBox(height: 16),
              ],
              if (!widget.shop) ...[
                TextField(
                  controller: note,
                  maxLength: 120,
                  decoration: const InputDecoration(labelText: 'Aclaración para la cocina (opcional)', hintText: 'Sin cebolla, bien cocida…', counterText: ''),
                  onSubmitted: (_) => go(),
                ),
                const SizedBox(height: 6),
                Wrap(spacing: 6, children: [for (final t in quickNotes) ActionChip(label: Text(t), onPressed: () => setState(() => note.text = _addNote(note.text, t)))]),
                const SizedBox(height: 12),
              ],
              Row(children: [
                const Text('Cantidad', style: TextStyle(fontWeight: FontWeight.w700)),
                const SizedBox(width: 12),
                IconButton.outlined(onPressed: () => setState(() => qty = (qty - 1).clamp(1, 99)), icon: const Icon(Icons.remove)),
                SizedBox(width: 44, child: Text('$qty', textAlign: TextAlign.center, style: const TextStyle(fontSize: 22, fontWeight: FontWeight.w800))),
                IconButton.outlined(onPressed: () => setState(() => qty = (qty + 1).clamp(1, 99)), icon: const Icon(Icons.add)),
              ]),
              if (error != null) Padding(padding: const EdgeInsets.only(top: 10), child: Text(error!, style: const TextStyle(color: red))),
            ]),
          ),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(context), child: const Text('Cancelar (Esc)')),
          FilledButton(
            onPressed: go,
            style: widget.returning ? FilledButton.styleFrom(backgroundColor: green) : null,
            child: Text(widget.shop ? '${widget.returning ? 'Devuelve' : 'Agregar'}${_chosen.isEmpty ? '' : ' $_chosen'} (Enter)' : 'Agregar al ticket (Enter)'),
          ),
        ],
      ),
    );
  }
}

/// Aclaraciones que más se usan (un toque y listo).
const quickNotes = ['Sin cebolla', 'Sin sal', 'Sin tacc', 'Bien cocida', 'Jugosa', 'Sin hielo', 'Aderezos aparte', 'Cortada al medio'];

String _addNote(String current, String add) {
  final c = current.trim();
  if (c.toLowerCase().contains(add.toLowerCase())) return c;
  return c.isEmpty ? add : '$c, ${add[0].toLowerCase()}${add.substring(1)}';
}

class NoteDialog extends StatefulWidget {
  const NoteDialog({super.key, required this.title, required this.current});
  final String title;
  final String current;
  @override
  State<NoteDialog> createState() => _NoteDialogState();
}

class _NoteDialogState extends State<NoteDialog> {
  late final note = TextEditingController(text: widget.current);

  @override
  Widget build(BuildContext context) => AlertDialog(
        title: Text('Aclaración · ${widget.title}'),
        content: SizedBox(
          width: 480,
          child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.stretch, children: [
            TextField(
              controller: note,
              autofocus: true,
              maxLength: 120,
              decoration: const InputDecoration(hintText: 'Sin cebolla, bien cocida…', counterText: ''),
              onSubmitted: (_) => Navigator.pop(context, note.text),
            ),
            const SizedBox(height: 8),
            Wrap(spacing: 6, runSpacing: 6, children: [
              for (final t in quickNotes) ActionChip(label: Text(t), onPressed: () => setState(() => note.text = _addNote(note.text, t))),
            ]),
          ]),
        ),
        actions: [
          if (widget.current.isNotEmpty) TextButton(onPressed: () => Navigator.pop(context, ''), child: const Text('Quitar aclaración')),
          TextButton(onPressed: () => Navigator.pop(context), child: const Text('Cancelar')),
          FilledButton(onPressed: () => Navigator.pop(context, note.text), child: const Text('Guardar (Enter)')),
        ],
      );
}

// ---------------------------------------------------------------- tickets en espera (F11)

class HeldDialog extends StatelessWidget {
  const HeldDialog({super.key, required this.caja});
  final Caja caja;

  @override
  Widget build(BuildContext context) => ListenableBuilder(
        listenable: caja,
        builder: (context, _) {
          final list = caja.held;
          return AlertDialog(
            title: const Text('Tickets en espera'),
            content: SizedBox(
              width: 560,
              child: SingleChildScrollView(
                child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.stretch, children: [
                  if (caja.cart.isNotEmpty && !caja.locked)
                    OutlinedButton.icon(
                      icon: const Icon(Icons.pause),
                      label: Text('Dejar en espera el ticket actual (${money(caja.total)})'),
                      onPressed: () async {
                        await caja.hold();
                        if (context.mounted && caja.held.length == 1) Navigator.pop(context);
                      },
                    ),
                  if (list.isEmpty) const Padding(padding: EdgeInsets.all(24), child: Text('No hay tickets esperando.', textAlign: TextAlign.center, style: TextStyle(color: muted))),
                  for (final (i, t) in list.indexed)
                    ListTile(
                      leading: CircleAvatar(backgroundColor: violetSoft, child: Text('${i + 1}', style: const TextStyle(color: violet, fontWeight: FontWeight.w800))),
                      title: Text((t['name'] ?? '').toString().isNotEmpty ? t['name'].toString() : 'Ticket ${i + 1}', style: const TextStyle(fontWeight: FontWeight.w700)),
                      subtitle: Text([
                        _time(t['at']),
                        ((t['lines'] as List?) ?? []).cast<Map>().map((l) => '${l['quantity']}× ${l['name']}').join(', '),
                      ].join(' · '), maxLines: 2, overflow: TextOverflow.ellipsis),
                      trailing: Row(mainAxisSize: MainAxisSize.min, children: [
                        Text(money((t['total'] as num?) ?? 0), style: const TextStyle(fontWeight: FontWeight.w800)),
                        IconButton(tooltip: 'Descartar', icon: const Icon(Icons.delete_outline, color: red), onPressed: () => caja.dropHeld(i)),
                        FilledButton(
                          onPressed: () async {
                            await caja.resume(i);
                            if (context.mounted) Navigator.pop(context);
                          },
                          child: const Text('Retomar'),
                        ),
                      ]),
                    ),
                ]),
              ),
            ),
            actions: [TextButton(onPressed: () => Navigator.pop(context), child: const Text('Cerrar (Esc)'))],
          );
        },
      );
}

// ---------------------------------------------------------------- pedido por teléfono (F1)

class PhoneOrderDialog extends StatefulWidget {
  const PhoneOrderDialog({super.key, required this.caja});
  final Caja caja;
  @override
  State<PhoneOrderDialog> createState() => _PhoneOrderDialogState();
}

class _PhoneOrderDialogState extends State<PhoneOrderDialog> {
  final name = TextEditingController();
  final phone = TextEditingController();
  final address = TextEditingController();
  final reference = TextEditingController();
  final notes = TextEditingController();
  final cash = TextEditingController();
  late String method = (widget.caja.delivery['enabled'] == true) ? 'delivery' : 'retiro';
  String pay = 'efectivo';
  int? zone;
  String? error;
  bool busy = false;
  final uuid = DateTime.now().microsecondsSinceEpoch.toString(); // el mismo si se reintenta: no se duplica

  Map<String, dynamic> get d => widget.caja.delivery;
  List<Map<String, dynamic>> get zones => ((d['zones'] as List?) ?? []).cast<Map>().map((z) => z.cast<String, dynamic>()).toList();
  double get shipping {
    if (method != 'delivery' || d['merchant_pays'] == true) return 0;
    if (zones.isNotEmpty) return ((zones.firstWhere((z) => z['id'] == zone, orElse: () => {})['cost'] as num?) ?? 0).toDouble();
    return ((d['fixed'] as num?) ?? 0).toDouble();
  }

  double get total => widget.caja.subtotal + shipping;

  Future<void> go() async {
    if (busy) return;
    setState(() {
      busy = true;
      error = null;
    });
    try {
      final r = await widget.caja.phoneOrder({
        'client_uuid': 'tel-$uuid',
        'first_name': name.text.trim(),
        'phone': phone.text.trim(),
        'delivery_method': method,
        'address': address.text.trim(),
        'reference': reference.text.trim(),
        'notes': notes.text.trim(),
        'zone_id': zone,
        'payment_method': pay,
        if (pay == 'efectivo' && parseMoney(cash.text) != null) 'cash_with': parseMoney(cash.text),
      });
      if (mounted) {
        Navigator.pop(context, {
          ...r,
          'customer_name': name.text.trim(),
          'sold_at': DateTime.now().toUtc().toIso8601String(),
          'delivery': method == 'delivery' ? 'Delivery: ${address.text.trim()}' : 'Retira en el local',
          'notes': [if (phone.text.trim().isNotEmpty) 'Tel. ${phone.text.trim()}', if (notes.text.trim().isNotEmpty) notes.text.trim()].join(' · '),
        });
      }
    } on ApiError catch (e) {
      if (mounted) setState(() => error = e.offline ? 'Hace falta internet para cargar un pedido por teléfono.' : e.message);
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }

  @override
  Widget build(BuildContext context) => AlertDialog(
        title: Row(children: [
          const Icon(Icons.phone_in_talk_outlined, color: violet),
          const SizedBox(width: 8),
          const Text('Pedido por teléfono'),
          const Spacer(),
          Text(money(total), style: const TextStyle(fontSize: 26, fontWeight: FontWeight.w900)),
        ]),
        content: SizedBox(
          width: 620,
          child: SingleChildScrollView(
            child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.stretch, children: [
              Text('${widget.caja.cart.length} producto(s) del ticket · ${money(widget.caja.subtotal)}', style: const TextStyle(color: muted)),
              const SizedBox(height: 12),
              Row(children: [
                Expanded(child: TextField(controller: name, autofocus: true, textCapitalization: TextCapitalization.words, decoration: const InputDecoration(labelText: 'Nombre'))),
                const SizedBox(width: 10),
                Expanded(child: TextField(controller: phone, keyboardType: TextInputType.phone, decoration: const InputDecoration(labelText: 'Teléfono (WhatsApp)'))),
              ]),
              const SizedBox(height: 12),
              SegmentedButton<String>(
                segments: [
                  ButtonSegment(value: 'delivery', label: const Text('🛵 Delivery (tus repartidores)'), enabled: d['enabled'] == true),
                  const ButtonSegment(value: 'retiro', label: Text('🛍 Retira en el local')),
                ],
                selected: {method},
                onSelectionChanged: (v) => setState(() => method = v.first),
              ),
              if (method == 'delivery') ...[
                const SizedBox(height: 12),
                TextField(controller: address, decoration: const InputDecoration(labelText: 'Dirección')),
                const SizedBox(height: 10),
                TextField(controller: reference, decoration: const InputDecoration(labelText: 'Referencia (piso, timbre, entre calles)')),
                const SizedBox(height: 10),
                if (zones.isNotEmpty)
                  Wrap(spacing: 8, runSpacing: 8, crossAxisAlignment: WrapCrossAlignment.center, children: [
                    const Text('Envío:', style: TextStyle(fontWeight: FontWeight.w700)),
                    for (final z in zones)
                      ChoiceChip(
                        label: Text('${z['label']} · ${d['merchant_pays'] == true ? 'gratis' : money(z['cost'] as num)}'),
                        selected: zone == z['id'],
                        onSelected: (_) => setState(() => zone = z['id'] as int),
                      ),
                  ])
                else
                  Text('Envío: ${shipping == 0 ? 'gratis' : money(shipping)}', style: const TextStyle(fontWeight: FontWeight.w700)),
              ],
              const SizedBox(height: 12),
              Row(children: [
                const Text('Paga con:', style: TextStyle(fontWeight: FontWeight.w700)),
                const SizedBox(width: 10),
                SegmentedButton<String>(
                  segments: const [ButtonSegment(value: 'efectivo', label: Text('Efectivo')), ButtonSegment(value: 'transferencia', label: Text('Transferencia'))],
                  selected: {pay},
                  onSelectionChanged: (v) => setState(() => pay = v.first),
                ),
                if (pay == 'efectivo') ...[
                  const SizedBox(width: 10),
                  Expanded(child: MoneyField(controller: cash, autofocus: false, label: 'Paga con (para el vuelto)')),
                ],
              ]),
              const SizedBox(height: 10),
              TextField(controller: notes, decoration: const InputDecoration(labelText: 'Nota del pedido (opcional)')),
              if (error != null) Padding(padding: const EdgeInsets.only(top: 10), child: Text(error!, style: const TextStyle(color: red))),
              const SizedBox(height: 8),
              const Text('Entra al tablero de Comandas como un pedido aceptado. Le podés mandar el seguimiento por WhatsApp.', style: TextStyle(color: muted, fontSize: 12)),
            ]),
          ),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(context), child: const Text('Cancelar')),
          FilledButton(onPressed: busy ? null : go, child: Text(busy ? 'Cargando…' : 'Cargar pedido')),
        ],
      );
}

class PhoneDoneDialog extends StatelessWidget {
  const PhoneDoneDialog({super.key, required this.order});
  final Map<String, dynamic> order;

  @override
  Widget build(BuildContext context) {
    final wa = order['whatsapp_url'] as String?;
    return AlertDialog(
      content: SizedBox(
        width: 560,
        child: SingleChildScrollView(
          child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Expanded(
            child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
              const Icon(Icons.check_circle, color: green, size: 46),
              const SizedBox(height: 10),
              Text('Pedido #${order['id']} cargado', style: const TextStyle(fontSize: 24, fontWeight: FontWeight.w800)),
              const SizedBox(height: 6),
              Text('Total ${money((order['total'] as num?) ?? 0)}${((order['shipping'] as num?) ?? 0) > 0 ? ' (envío ${money(order['shipping'] as num)})' : ''}', style: const TextStyle(fontSize: 18)),
              const SizedBox(height: 10),
              const Text('Ya está en el tablero de Comandas, en la cocina. Desde ahí lo asignás a tu repartidor.', style: TextStyle(color: muted)),
              const SizedBox(height: 10),
              TextButton.icon(
                icon: const Icon(Icons.copy),
                label: const Text('Copiar link de seguimiento'),
                onPressed: () {
                  Clipboard.setData(ClipboardData(text: (order['track_url'] ?? '').toString()));
                  toast(context, 'Link copiado: pegalo en el chat con el cliente.');
                },
              ),
            ]),
          ),
          if (wa != null) ...[
            const SizedBox(width: 18),
            Container(
              padding: const EdgeInsets.all(12),
              decoration: BoxDecoration(color: greenSoft, borderRadius: BorderRadius.circular(16)),
              child: Column(mainAxisSize: MainAxisSize.min, children: [
                const Text('Mandale el seguimiento', style: TextStyle(fontWeight: FontWeight.w800)),
                const SizedBox(height: 8),
                Container(color: Colors.white, padding: const EdgeInsets.all(8), child: QrImageView(data: wa, size: 160)),
                const SizedBox(height: 6),
                const Text('Escanealo con el celular del local:\nabre WhatsApp con el mensaje listo', textAlign: TextAlign.center, style: TextStyle(color: muted, fontSize: 12)),
              ]),
            ),
          ],
        ])),
      ),
      actions: [FilledButton(autofocus: true, onPressed: () => Navigator.pop(context), child: const Text('Listo (Enter)'))],
    );
  }
}

// ---------------------------------------------------------------- retiros e ingresos de efectivo (Ctrl+E)

class CashMovementDialog extends StatefulWidget {
  const CashMovementDialog({super.key, required this.caja});
  final Caja caja;
  @override
  State<CashMovementDialog> createState() => _CashMovementDialogState();
}

class _CashMovementDialogState extends State<CashMovementDialog> {
  String kind = 'retiro';
  final amount = TextEditingController();
  final reason = TextEditingController();
  String? error;
  bool busy = false;

  Future<void> go() async {
    final v = parseMoney(amount.text);
    if (v == null || v <= 0) {
      setState(() => error = 'Poné el importe.');
      return;
    }
    if (reason.text.trim().length < 3) {
      setState(() => error = 'Poné el motivo (por ejemplo: pago al proveedor de bebidas).');
      return;
    }
    final caja = widget.caja;
    String? token;
    if (kind == 'retiro' && !caja.isOwner) {
      token = await askOwner(context, caja, 'Retiro de ${money(v)}');
      if (token == null) return;
    }
    setState(() => busy = true);
    try {
      await caja.addMovement(kind, v, reason.text.trim(), asToken: token);
      if (mounted) Navigator.pop(context, true);
    } on ApiError catch (e) {
      if (mounted) setState(() => error = e.offline ? 'Hace falta internet para registrar el movimiento.' : e.message);
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final moves = ((widget.caja.shift?['movements'] as List?) ?? []).cast<Map>();
    return AlertDialog(
      title: const Text('Retiro o ingreso de efectivo'),
      content: SizedBox(
        width: 480,
        child: SingleChildScrollView(
          child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.stretch, children: [
            SegmentedButton<String>(
              segments: const [
                ButtonSegment(value: 'retiro', label: Text('Retiro (sale plata)'), icon: Icon(Icons.north_east)),
                ButtonSegment(value: 'ingreso', label: Text('Ingreso (entra plata)'), icon: Icon(Icons.south_west)),
              ],
              selected: {kind},
              onSelectionChanged: (v) => setState(() => kind = v.first),
            ),
            const SizedBox(height: 12),
            MoneyField(controller: amount, label: 'Importe', onSubmit: go),
            const SizedBox(height: 10),
            TextField(
              controller: reason,
              maxLength: 120,
              decoration: InputDecoration(labelText: 'Motivo', hintText: kind == 'retiro' ? 'Pago al proveedor de pan' : 'Cambio del banco', counterText: ''),
              onSubmitted: (_) => go(),
            ),
            Text(kind == 'retiro' ? 'Lo autoriza el dueño. Se descuenta del efectivo que tiene que haber al cerrar.' : 'Se suma al efectivo que tiene que haber al cerrar.',
                style: const TextStyle(color: muted, fontSize: 12)),
            if (error != null) Padding(padding: const EdgeInsets.only(top: 10), child: Text(error!, style: const TextStyle(color: red))),
            if (moves.isNotEmpty) ...[
              const Divider(height: 24),
              const Text('En esta caja', style: TextStyle(fontWeight: FontWeight.w700)),
              for (final m in moves) _kv('${m['label']} · ${m['reason']}', '${m['kind'] == 'retiro' ? '-' : '+'}${money(m['amount'] as num)}'),
            ],
          ]),
        ),
      ),
      actions: [
        TextButton(onPressed: () => Navigator.pop(context), child: const Text('Cancelar')),
        FilledButton(onPressed: busy ? null : go, child: Text(kind == 'retiro' ? 'Registrar retiro' : 'Registrar ingreso')),
      ],
    );
  }
}

// ---------------------------------------------------------------- salón (mesas)

/// Plano del salón por zona: libre, ocupada (personas, tiempo y monto) o pidió la cuenta (se imprimió la pre-cuenta).
class SalonView extends StatefulWidget {
  const SalonView({super.key, required this.caja, required this.onOpen, required this.onBack});
  final Caja caja;
  final void Function(int id) onOpen;
  final VoidCallback onBack;
  @override
  State<SalonView> createState() => _SalonViewState();
}

class _SalonViewState extends State<SalonView> {
  String? area;
  Timer? _tick;

  @override
  void initState() {
    super.initState();
    _tick = Timer.periodic(const Duration(seconds: 30), (_) {
      if (mounted) setState(() {}); // avanzan los minutos de cada mesa
    });
  }

  @override
  void dispose() {
    _tick?.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final caja = widget.caja;
    final areas = {for (final t in caja.tables) t['area'].toString()}.toList();
    final current = area != null && areas.contains(area) ? area! : (areas.isEmpty ? '' : areas.first);
    final tables = caja.tables.where((t) => t['area'] == current).toList();
    final busy = caja.tabs.length;
    final bills = caja.tabs.values.where((t) => (t as Map)['bill'] == true).length;
    final cols = tables.fold<int>(0, (a, t) => (t['col'] as int) + 1 > a ? (t['col'] as int) + 1 : a).clamp(4, 12);
    final rows = tables.fold<int>(0, (a, t) => (t['row'] as int) + 1 > a ? (t['row'] as int) + 1 : a);
    return Padding(
      padding: const EdgeInsets.fromLTRB(20, 16, 20, 12),
      child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        Row(children: [
          IconButton(tooltip: 'Volver al mostrador (Esc)', onPressed: widget.onBack, icon: const Icon(Icons.arrow_back)),
          const Text('Salón', style: TextStyle(fontSize: 22, fontWeight: FontWeight.w800)),
          const SizedBox(width: 12),
          _tag('Libres ${caja.tables.length - busy}', greenSoft, const Color(0xFF0B6B45)),
          _tag('Ocupadas ${busy - bills}', violetSoft, violetDark),
          if (bills > 0) _tag('Pidieron la cuenta $bills', const Color(0xFFFFF4E5), orange),
          const Spacer(),
          if (areas.length > 1)
            SegmentedButton<String>(
              showSelectedIcon: false,
              segments: [for (final a in areas) ButtonSegment(value: a, label: Text(a))],
              selected: {current},
              onSelectionChanged: (v) => setState(() => area = v.first),
            ),
        ]),
        const SizedBox(height: 12),
        Expanded(
          child: Container(
            padding: const EdgeInsets.all(16),
            decoration: BoxDecoration(color: const Color(0xFFFBF9FE), borderRadius: BorderRadius.circular(18), border: Border.all(color: line)),
            child: tables.isEmpty
                ? const Center(child: Text('Todavía no hay mesas. Cargalas en el panel: Caja → Armar mesas y promos.', style: TextStyle(color: muted)))
                : LayoutBuilder(builder: (context, box) {
                    final w = (box.maxWidth - (cols - 1) * 14) / cols;
                    final h = rows == 0 ? 110.0 : ((box.maxHeight - (rows - 1) * 14) / rows).clamp(90.0, 140.0);
                    return SingleChildScrollView(
                      child: SizedBox(
                        height: rows * (h + 14),
                        child: Stack(children: [
                          for (final t in tables)
                            Positioned(
                              left: (t['col'] as int) * (w + 14),
                              top: (t['row'] as int) * (h + 14),
                              width: t['shape'] == 'long' ? w * 2 + 14 : w,
                              height: h,
                              child: _table(t),
                            ),
                        ]),
                      ),
                    );
                  }),
          ),
        ),
        const SizedBox(height: 6),
        const Text('Tocá una mesa para abrirla o seguir cargándola. La cuenta queda guardada en esta compu.', style: TextStyle(color: muted)),
      ]),
    );
  }

  Widget _tag(String text, Color bg, Color fg) => Container(
        margin: const EdgeInsets.only(right: 6),
        padding: const EdgeInsets.symmetric(horizontal: 9, vertical: 3),
        decoration: BoxDecoration(color: bg, borderRadius: BorderRadius.circular(99)),
        child: Text(text, style: TextStyle(color: fg, fontWeight: FontWeight.w700, fontSize: 12)),
      );

  Widget _table(Map<String, dynamic> t) {
    final caja = widget.caja;
    final id = t['id'] as int;
    final tab = caja.tabOf(id);
    final calling = caja.callsFor(id); // pidieron desde el QR: mozo o cuenta
    final bill = tab?['bill'] == true || calling.any((c) => c['kind'] == 'cuenta');
    final opened = DateTime.tryParse((tab?['opened_at'] ?? '').toString());
    final mins = opened == null ? 0 : DateTime.now().difference(opened).inMinutes;
    final color = tab == null ? Colors.white : (bill ? const Color(0xFFFFF4E5) : violetSoft);
    final border = tab == null ? line : (bill ? const Color(0xFFF59E0B) : violet);
    final fg = tab == null ? ink : (bill ? orange : violetDark);
    final round = t['shape'] == 'round';
    return Material(
      color: color,
      shape: round ? CircleBorder(side: BorderSide(color: border, width: 2)) : RoundedRectangleBorder(borderRadius: BorderRadius.circular(16), side: BorderSide(color: border, width: 2)),
      child: InkWell(
        customBorder: round ? const CircleBorder() : RoundedRectangleBorder(borderRadius: BorderRadius.circular(16)),
        onTap: () => widget.onOpen(id),
        child: Padding(
          padding: const EdgeInsets.all(6),
          child: FittedBox(
            fit: BoxFit.scaleDown,
            child: Column(mainAxisSize: MainAxisSize.min, children: [
              Text(t['name'].toString(), style: TextStyle(fontSize: 22, fontWeight: FontWeight.w900, color: fg)),
              if (calling.isNotEmpty)
                Container(
                  margin: const EdgeInsets.only(bottom: 2),
                  padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 2),
                  decoration: BoxDecoration(color: const Color(0xFFDC2626), borderRadius: BorderRadius.circular(99)),
                  child: Text(calling.any((c) => c['kind'] == 'cuenta') ? '🧾 Cuenta' : '🔔 Mozo', style: const TextStyle(color: Colors.white, fontSize: 12, fontWeight: FontWeight.w800)),
                ),
              if (tab == null)
                Text('Libre · ${t['seats']} lug.', style: const TextStyle(color: muted, fontSize: 12, fontWeight: FontWeight.w600))
              else ...[
                Text(bill ? 'Pidió la cuenta' : '${tab['guests'] != null ? '${tab['guests']} pers · ' : ''}${mins < 60 ? '$mins min' : '${mins ~/ 60} h ${(mins % 60).toString().padLeft(2, '0')}'}',
                    style: TextStyle(color: fg, fontSize: 12, fontWeight: FontWeight.w600)),
                Text(money(caja.tabTotal(tab)), style: TextStyle(color: fg, fontSize: 13, fontWeight: FontWeight.w800)),
              ],
            ]),
          ),
        ),
      ),
    );
  }
}

class GuestsDialog extends StatelessWidget {
  const GuestsDialog({super.key});
  @override
  Widget build(BuildContext context) => AlertDialog(
        title: const Text('¿Cuántas personas?'),
        content: SizedBox(
          width: 360,
          child: Wrap(spacing: 8, runSpacing: 8, children: [
            for (var n = 1; n <= 12; n++)
              SizedBox(width: 72, height: 56, child: OutlinedButton(onPressed: () => Navigator.pop(context, n), child: Text('$n', style: const TextStyle(fontSize: 20, fontWeight: FontWeight.w800)))),
          ]),
        ),
      );
}

class MoveTableDialog extends StatelessWidget {
  const MoveTableDialog({super.key, required this.caja});
  final Caja caja;
  @override
  Widget build(BuildContext context) => AlertDialog(
        title: Text('Mover ${caja.tableLabel(caja.table!)} a…'),
        content: SizedBox(
          width: 520,
          child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
            const Text('Si la otra mesa está ocupada, se juntan las cuentas.', style: TextStyle(color: muted)),
            const SizedBox(height: 12),
            Wrap(spacing: 8, runSpacing: 8, children: [
              for (final t in caja.tables)
                if (t['id'] != caja.table)
                  ActionChip(
                    avatar: Icon(caja.tabOf(t['id'] as int) == null ? Icons.event_seat_outlined : Icons.groups_2_outlined, size: 18),
                    label: Text('${t['name']}${caja.tabOf(t['id'] as int) == null ? '' : ' · ocupada'}'),
                    onPressed: () => Navigator.pop(context, t['id'] as int),
                  ),
            ]),
          ]),
        ),
        actions: [TextButton(onPressed: () => Navigator.pop(context), child: const Text('Cancelar'))],
      );
}

/// Dividir la cuenta: por productos (se cobra lo elegido y el resto sigue en la mesa) o en partes iguales (cada parte
/// con su medio; queda una sola venta con varios pagos). Devuelve Map<índice, cantidad> o la lista de pagos.
class SplitDialog extends StatefulWidget {
  const SplitDialog({super.key, required this.caja});
  final Caja caja;
  @override
  State<SplitDialog> createState() => _SplitDialogState();
}

class _SplitDialogState extends State<SplitDialog> {
  bool byItems = true;
  final picked = <int, int>{};
  int parts = 2;
  final methods = <int, String>{}; // parte -> medio (las cobradas)
  String method = 'efectivo';

  Caja get caja => widget.caja;
  List<double> get amounts {
    final total = caja.total;
    final each = (total / parts * 100).floor() / 100;
    return [for (var i = 0; i < parts; i++) i == parts - 1 ? double.parse((total - each * (parts - 1)).toStringAsFixed(2)) : each];
  }

  @override
  Widget build(BuildContext context) {
    final part = caja.totalFor(picked);
    return AlertDialog(
      title: Row(children: [Text('Dividir · ${caja.tableLabel(caja.table!)}'), const Spacer(), Text(money(caja.total), style: const TextStyle(fontSize: 26, fontWeight: FontWeight.w900))]),
      content: SizedBox(
        width: 640,
        child: SingleChildScrollView(
          child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.stretch, children: [
            SegmentedButton<bool>(
              segments: const [ButtonSegment(value: true, label: Text('Por productos')), ButtonSegment(value: false, label: Text('En partes iguales'))],
              selected: {byItems},
              onSelectionChanged: methods.isNotEmpty ? null : (v) => setState(() => byItems = v.first),
            ),
            const SizedBox(height: 12),
            if (byItems) ...[
              const Text('Elegí lo que paga esta persona. Lo demás sigue en la mesa.', style: TextStyle(color: muted)),
              for (final (i, l) in caja.cart.indexed)
                ListTile(
                  dense: true,
                  title: Text(l.name, style: const TextStyle(fontWeight: FontWeight.w700)),
                  subtitle: Text([if (l.modifiers.isNotEmpty) l.modifiersText, '${l.quantity} × ${money(l.unit)}'].join(' · ')),
                  trailing: Row(mainAxisSize: MainAxisSize.min, children: [
                    IconButton(onPressed: (picked[i] ?? 0) > 0 ? () => setState(() => picked[i] = picked[i]! - 1) : null, icon: const Icon(Icons.remove_circle_outline)),
                    SizedBox(width: 28, child: Text('${picked[i] ?? 0}', textAlign: TextAlign.center, style: const TextStyle(fontSize: 18, fontWeight: FontWeight.w800))),
                    IconButton(onPressed: (picked[i] ?? 0) < l.quantity ? () => setState(() => picked[i] = (picked[i] ?? 0) + 1) : null, icon: const Icon(Icons.add_circle_outline)),
                  ]),
                ),
              const Divider(),
              Row(children: [
                const Text('Esta cuenta', style: TextStyle(fontSize: 18, fontWeight: FontWeight.w700)),
                const Spacer(),
                Text(money(part), style: const TextStyle(fontSize: 26, fontWeight: FontWeight.w900)),
              ]),
            ] else ...[
              Row(children: [
                const Text('Entre', style: TextStyle(fontSize: 16)),
                const SizedBox(width: 10),
                for (final n in [2, 3, 4, 5, 6])
                  Padding(
                    padding: const EdgeInsets.only(right: 6),
                    child: ChoiceChip(label: Text('$n'), selected: parts == n, onSelected: methods.isNotEmpty ? null : (_) => setState(() => parts = n)),
                  ),
                const Text('personas'),
              ]),
              const SizedBox(height: 10),
              for (final (i, a) in amounts.indexed)
                Container(
                  margin: const EdgeInsets.only(bottom: 6),
                  padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
                  decoration: BoxDecoration(color: methods[i] != null ? greenSoft : Colors.white, borderRadius: BorderRadius.circular(12), border: Border.all(color: line)),
                  child: Row(children: [
                    Text('Parte ${i + 1}', style: const TextStyle(fontWeight: FontWeight.w700)),
                    const SizedBox(width: 12),
                    Text(money(a), style: const TextStyle(fontSize: 20, fontWeight: FontWeight.w900)),
                    const Spacer(),
                    if (methods[i] != null)
                      Text('✓ ${_methodLabel(methods[i])}', style: const TextStyle(color: green, fontWeight: FontWeight.w700))
                    else if (methods.length == i)
                      Flexible(
                        child: FittedBox(
                          fit: BoxFit.scaleDown,
                          alignment: Alignment.centerRight,
                          child: Row(mainAxisSize: MainAxisSize.min, children: [
                            for (final m in caja.methods)
                              Padding(
                                padding: const EdgeInsets.only(left: 6),
                                child: FilledButton.tonal(
                                  style: FilledButton.styleFrom(padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10)),
                                  onPressed: () => setState(() => methods[i] = m['id'] as String),
                                  child: Text(m['label'].toString()),
                                ),
                              ),
                          ]),
                        ),
                      ),
                  ]),
                ),
              const Text('Cobrá cada parte con su medio; al cobrar la última se registra la venta.', style: TextStyle(color: muted, fontSize: 12)),
            ],
          ]),
        ),
      ),
      actions: [
        TextButton(onPressed: () => Navigator.pop(context), child: Text(methods.isEmpty ? 'Cancelar' : 'Cancelar (no se registra nada)')),
        if (byItems)
          FilledButton(onPressed: picked.values.any((v) => v > 0) ? () => Navigator.pop(context, {for (final e in picked.entries) if (e.value > 0) e.key: e.value}) : null, child: const Text('Cobrar esta cuenta'))
        else
          FilledButton(
            onPressed: methods.length == parts
                ? () => Navigator.pop(context, [for (final (i, a) in amounts.indexed) <String, dynamic>{'method': methods[i], 'amount': a}])
                : null,
            style: FilledButton.styleFrom(backgroundColor: green),
            child: const Text('Registrar la venta'),
          ),
      ],
    );
  }
}

// ---------------------------------------------------------------- cliente frecuente (Ctrl+K)

class CustomerDialog extends StatefulWidget {
  const CustomerDialog({super.key, required this.caja});
  final Caja caja;
  @override
  State<CustomerDialog> createState() => _CustomerDialogState();
}

class _CustomerDialogState extends State<CustomerDialog> {
  final phone = TextEditingController();
  Map<String, dynamic>? found;
  String? error;
  bool busy = false;

  Future<void> search() async {
    setState(() {
      busy = true;
      error = null;
      found = null;
    });
    try {
      final c = await widget.caja.findCustomer(phone.text);
      if (!mounted) return;
      setState(() {
        found = c;
        if (c == null) error = 'No hay ningún cliente con cuenta Trappi con ese teléfono.';
      });
    } on ApiError catch (e) {
      if (mounted) setState(() => error = e.offline ? 'Hace falta internet para buscar al cliente.' : e.message);
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final c = found;
    final last = ((c?['last_items'] as List?) ?? []).cast<Map>().map((m) => m.cast<String, dynamic>()).toList();
    final favs = ((c?['favorites'] as List?) ?? []).cast<Map>();
    return AlertDialog(
      title: const Text('Cliente'),
      content: SizedBox(
        width: 640,
        child: SingleChildScrollView(
          child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.stretch, children: [
            TextField(
              controller: phone,
              autofocus: true,
              keyboardType: TextInputType.phone,
              style: const TextStyle(fontSize: 20),
              decoration: InputDecoration(prefixIcon: const Icon(Icons.phone), labelText: 'Teléfono', suffixIcon: busy ? const Padding(padding: EdgeInsets.all(12), child: CircularProgressIndicator(strokeWidth: 2)) : null),
              onSubmitted: (_) => search(),
            ),
            if (error != null) Padding(padding: const EdgeInsets.only(top: 10), child: Text(error!, style: const TextStyle(color: muted))),
            if (c != null) ...[
              const SizedBox(height: 14),
              Row(children: [
                CircleAvatar(radius: 26, backgroundColor: violetSoft, child: Text(c['name'].toString()[0], style: const TextStyle(fontSize: 22, fontWeight: FontWeight.w900, color: violet))),
                const SizedBox(width: 12),
                Expanded(
                  child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                    Row(children: [
                      Flexible(child: Text(c['name'].toString(), overflow: TextOverflow.ellipsis, style: const TextStyle(fontSize: 22, fontWeight: FontWeight.w800))),
                      if (c['points'] != null) ...[
                        const SizedBox(width: 8),
                        Container(
                          padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 2),
                          decoration: BoxDecoration(color: violetSoft, borderRadius: BorderRadius.circular(99)),
                          child: Text('⭐ ${c['points']} Puntos Trappi', style: const TextStyle(color: violetDark, fontWeight: FontWeight.w700, fontSize: 12)),
                        ),
                      ],
                    ]),
                    Text(c['purchases'] == 0 ? 'Todavía no compró en este local' : '${c['purchases']} compras · gasta en promedio ${money(c['average'] as num)}',
                        style: const TextStyle(color: muted)),
                    if (favs.isNotEmpty) Text('Lo que más pide: ${favs.map((f) => f['name']).join(', ')}', style: const TextStyle(color: muted)),
                  ]),
                ),
              ]),
              if (last.isNotEmpty) ...[
                const SizedBox(height: 12),
                Container(
                  padding: const EdgeInsets.all(12),
                  decoration: BoxDecoration(border: Border.all(color: line), borderRadius: BorderRadius.circular(12)),
                  child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                    Text('Último pedido · ${_time(c['last_at'])}', style: const TextStyle(fontWeight: FontWeight.w700)),
                    for (final i in last)
                      Text('${i['quantity']}× ${i['name']}${(i['modifiers_text'] ?? '').toString().isNotEmpty ? ' · ${i['modifiers_text']}' : ''}', style: const TextStyle(color: muted)),
                    Text(money((c['last_total'] as num?) ?? 0), style: const TextStyle(fontWeight: FontWeight.w900, fontSize: 18)),
                  ]),
                ),
              ],
              const SizedBox(height: 8),
              const Text('Con el cliente elegido, los Puntos Trappi de la venta van directo a su cuenta (sin escanear el QR).', style: TextStyle(color: muted, fontSize: 12)),
            ],
          ]),
        ),
      ),
      actions: [
        TextButton(onPressed: () => Navigator.pop(context), child: const Text('Cerrar')),
        if (c == null) FilledButton(onPressed: busy ? null : search, child: const Text('Buscar (Enter)')),
        if (c != null && last.isNotEmpty && !widget.caja.locked)
          OutlinedButton.icon(
            icon: const Icon(Icons.replay),
            label: const Text('Repetir el último pedido'),
            onPressed: () {
              widget.caja.setAccount(c);
              final n = widget.caja.repeat(last);
              Navigator.pop(context);
              toast(context, n == 0 ? 'Esos productos ya no están a la venta.' : 'Listo: se cargó el último pedido.');
            },
          ),
        if (c != null)
          FilledButton(
            onPressed: () {
              widget.caja.setAccount(c);
              Navigator.pop(context);
            },
            child: const Text('Usar en esta venta'),
          ),
      ],
    );
  }
}

// ---------------------------------------------------------------- resumen del día (Ctrl+R)

class DayReportDialog extends StatefulWidget {
  const DayReportDialog({super.key, required this.caja, required this.token, this.data});
  final Caja caja;
  final String token;
  final Map<String, dynamic>? data; // para las pruebas
  @override
  State<DayReportDialog> createState() => _DayReportDialogState();
}

class _DayReportDialogState extends State<DayReportDialog> {
  Map<String, dynamic>? r;
  String? error;

  @override
  void initState() {
    super.initState();
    r = widget.data;
    if (r == null) load();
  }

  Future<void> load() async {
    try {
      final d = await widget.caja.dayReport(asToken: widget.token);
      if (mounted) setState(() => r = d);
    } on ApiError catch (e) {
      if (mounted) setState(() => error = e.offline ? 'Hace falta internet para ver el resumen.' : e.message);
    }
  }

  Widget _kpi(String label, String value, {String? sub, Color? subColor}) => Expanded(
        child: Container(
          margin: const EdgeInsets.only(right: 10),
          padding: const EdgeInsets.all(12),
          decoration: BoxDecoration(border: Border.all(color: line), borderRadius: BorderRadius.circular(14)),
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text(label, style: const TextStyle(color: muted)),
            FittedBox(fit: BoxFit.scaleDown, child: Text(value, style: const TextStyle(fontSize: 26, fontWeight: FontWeight.w900))),
            if (sub != null) Text(sub, style: TextStyle(color: subColor ?? muted, fontWeight: FontWeight.w700, fontSize: 12)),
          ]),
        ),
      );

  @override
  Widget build(BuildContext context) {
    final d = r;
    Widget body;
    if (error != null) {
      body = Text(error!, style: const TextStyle(color: red));
    } else if (d == null) {
      body = const Padding(padding: EdgeInsets.all(30), child: Center(child: CircularProgressIndicator()));
    } else {
      final change = (d['change_pct'] as num?)?.toDouble();
      final hours = ((d['by_hour'] as List?) ?? []).cast<Map>();
      final maxH = hours.fold<double>(1, (a, h) => (h['total'] as num).toDouble() > a ? (h['total'] as num).toDouble() : a);
      final top = ((d['top'] as List?) ?? []).cast<Map>();
      final total = (d['total'] as num).toDouble();
      body = Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        Row(children: [
          _kpi('Vendido hoy', money(total),
              sub: change == null ? 'sin datos de la semana pasada' : '${change >= 0 ? '▲' : '▼'} ${change.abs().toStringAsFixed(0)}% vs. hace una semana', subColor: change == null ? null : (change >= 0 ? green : red)),
          _kpi('Ventas', '${d['count']}'),
          _kpi('Ticket promedio', money((d['average'] as num?) ?? 0)),
          _kpi('Mostrador / online', total == 0 ? '—' : '${((d['counter'] as num) / total * 100).round()}% / ${((d['online'] as num) / total * 100).round()}%'),
        ]),
        const SizedBox(height: 14),
        SizedBox(
          height: 250,
          child: Row(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
            Expanded(
              flex: 3,
              child: Container(
                padding: const EdgeInsets.all(12),
                decoration: BoxDecoration(border: Border.all(color: line), borderRadius: BorderRadius.circular(14)),
                child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  const Text('Ventas por hora', style: TextStyle(fontWeight: FontWeight.w700)),
                  const SizedBox(height: 8),
                  Expanded(
                    child: Row(crossAxisAlignment: CrossAxisAlignment.end, children: [
                      for (final h in hours)
                        Expanded(
                          child: Padding(
                            padding: const EdgeInsets.symmetric(horizontal: 3),
                            child: Column(mainAxisAlignment: MainAxisAlignment.end, children: [
                              Flexible(
                                child: FractionallySizedBox(
                                  heightFactor: ((h['total'] as num).toDouble() / maxH).clamp(.03, 1),
                                  child: Tooltip(
                                    message: money(h['total'] as num),
                                    child: Container(decoration: const BoxDecoration(color: violet, borderRadius: BorderRadius.vertical(top: Radius.circular(6)))),
                                  ),
                                ),
                              ),
                              const SizedBox(height: 4),
                              Text('${h['hour']}', style: const TextStyle(color: muted, fontSize: 11)),
                            ]),
                          ),
                        ),
                    ]),
                  ),
                ]),
              ),
            ),
            const SizedBox(width: 10),
            Expanded(
              flex: 2,
              child: Container(
                padding: const EdgeInsets.all(12),
                decoration: BoxDecoration(border: Border.all(color: line), borderRadius: BorderRadius.circular(14)),
                child: ListView(children: [
                  const Text('Más vendidos hoy', style: TextStyle(fontWeight: FontWeight.w700)),
                  for (final t in top)
                    Row(children: [
                      Expanded(child: Text(t['name'].toString(), overflow: TextOverflow.ellipsis, style: TextStyle(color: t['out'] == true ? red : ink))),
                      Text('${t['quantity']}', style: const TextStyle(fontWeight: FontWeight.w800)),
                      if (widget.caja.feature('stock'))
                      TextButton(
                        onPressed: () async {
                          try {
                            await widget.caja.setStock(t['product_id'] as int, t['out'] == true ? 'back' : 'out');
                            setState(() => t['out'] = t['out'] != true);
                          } on ApiError catch (e) {
                            if (context.mounted) toast(context, e.message, error: true);
                          }
                        },
                        child: Text(t['out'] == true ? 'Reponer' : 'Agotar'),
                      ),
                    ]),
                ]),
              ),
            ),
          ]),
        ),
        const SizedBox(height: 10),
        Text([
          if (((d['tips'] as num?) ?? 0) > 0) 'Propinas ${money(d['tips'] as num)}',
          if (((d['promos'] as num?) ?? 0) > 0) 'Promos ${money(d['promos'] as num)}',
          'Agotar acá lo saca al instante de la app y la web',
        ].join(' · '), style: const TextStyle(color: muted)),
      ]);
    }
    final shift = (d?['shift'] as Map?)?.cast<String, dynamic>();
    return AlertDialog(
      title: Text('Resumen del día${d != null ? ' · ${d['date']}' : ''}'),
      content: SizedBox(width: 860, child: SingleChildScrollView(child: body)),
      actions: [
        if (shift != null)
          TextButton.icon(
            icon: const Icon(Icons.print_outlined),
            label: const Text('Corte parcial (X)'),
            onPressed: () async {
              final err = await printClose(widget.caja, {...shift, 'closed_at': DateTime.now().toUtc().toIso8601String(), 'closed_by': widget.caja.cashier?['name']},
                  title: 'CORTE PARCIAL (X)');
              if (context.mounted) toast(context, err ?? 'Corte parcial impreso. La caja sigue abierta.', error: err != null);
            },
          ),
        FilledButton(onPressed: () => Navigator.pop(context), child: const Text('Cerrar (Esc)')),
      ],
    );
  }
}
