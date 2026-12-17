"""Diseño de los emails de Trappi (resumen semanal, descuentos): HTML con tablas y estilos en línea,
que es lo que respetan Gmail, Outlook y las apps de correo. Sin imágenes (Gmail las bloquea a veces):
la marca va en texto. Todo lo que viene de datos pasa por escape().
"""
from markupsafe import escape

VIOLET = '#6C2BD9'
INK = '#1B1230'
MUTED = '#6E6785'
LINE = '#E7E1F1'
BG = '#F5F2FA'
LIME = '#D4FF3F'
GREEN = '#0B6B45'
RED = '#B42318'
FONT = "-apple-system,'Segoe UI',Roboto,Helvetica,Arial,sans-serif"


def e(v) -> str:
    return str(escape('' if v is None else v))


def button(label: str, url: str) -> str:
    return (f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" style="margin:22px 0 4px"><tr>'
            f'<td bgcolor="{VIOLET}" style="border-radius:12px">'
            f'<a href="{e(url)}" style="display:inline-block;padding:14px 26px;font-family:{FONT};font-size:16px;font-weight:700;'
            f'color:#ffffff;text-decoration:none;border-radius:12px">{e(label)}</a></td></tr></table>')


def stats(items: list[tuple[str, str, str]]) -> str:
    """Fila de números grandes: (valor, etiqueta, nota opcional con HTML ya armado)."""
    cells = []
    for value, label, note in items:
        extra = f'<div style="margin-top:6px">{note}</div>' if note else ''
        cells.append(f'<td width="{100 // len(items)}%" valign="top" style="padding:4px">'
                     f'<div style="background:{BG};border-radius:14px;padding:14px 12px">'
                     f'<div style="font-family:{FONT};font-size:22px;font-weight:800;color:{INK};line-height:1.2">{e(value)}</div>'
                     f'<div style="font-family:{FONT};font-size:13px;color:{MUTED};margin-top:2px">{e(label)}</div>{extra}</div></td>')
    return f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="margin:6px 0 0"><tr>{"".join(cells)}</tr></table>'


def chip(text: str, good: bool) -> str:
    color, bg = (GREEN, '#E3F6EC') if good else (RED, '#FEE4E2')
    return f'<span style="display:inline-block;white-space:nowrap;padding:2px 8px;border-radius:20px;background:{bg};color:{color};font-family:{FONT};font-size:12px;font-weight:700">{e(text)}</span>'


def heading(text: str) -> str:
    return f'<p style="margin:22px 0 8px;font-family:{FONT};font-size:13px;font-weight:700;letter-spacing:.06em;text-transform:uppercase;color:{MUTED}">{e(text)}</p>'


def paragraph(html: str, size: int = 16) -> str:
    return f'<p style="margin:0 0 12px;font-family:{FONT};font-size:{size}px;line-height:1.5;color:{INK}">{html}</p>'


def notice(html: str, good: bool = False) -> str:
    color, bg, border = (GREEN, '#E3F6EC', '#B7E4CB') if good else ('#B45309', '#FFF4E5', '#FAD7A0')
    return (f'<div style="margin:14px 0 0;padding:12px 14px;border-radius:12px;background:{bg};border:1px solid {border};'
            f'font-family:{FONT};font-size:14px;line-height:1.45;color:{color}">{html}</div>')


def page(*, title: str, preheader: str, kicker: str, body: str, footer: str) -> str:
    """El email entero: franja violeta con la marca, tarjeta blanca y pie chico (motivo del email y la baja)."""
    return f'''<!doctype html>
<html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light"><meta name="supported-color-schemes" content="light"><title>{e(title)}</title></head>
<body style="margin:0;padding:0;background:{BG}">
<div style="display:none;max-height:0;overflow:hidden;opacity:0;color:transparent">{e(preheader)}&#8199;&#65279;&#847;&#8199;&#65279;&#847;&#8199;&#65279;&#847;</div>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" bgcolor="{BG}" style="background:{BG}"><tr><td align="center" style="padding:24px 12px">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="max-width:600px">
<tr><td bgcolor="{VIOLET}" style="background:{VIOLET};border-radius:20px 20px 0 0;padding:22px 28px">
  <div style="font-family:{FONT};font-size:26px;font-weight:800;color:#ffffff;letter-spacing:-.02em">trappi<span style="color:{LIME}">.</span></div>
  <div style="font-family:{FONT};font-size:14px;color:#E9DDFF;margin-top:4px">{e(kicker)}</div>
</td></tr>
<tr><td bgcolor="#ffffff" style="background:#ffffff;border-radius:0 0 20px 20px;padding:26px 28px 28px">
  <h1 style="margin:0 0 14px;font-family:{FONT};font-size:24px;line-height:1.25;color:{INK}">{e(title)}</h1>
  {body}
</td></tr>
<tr><td style="padding:18px 28px;font-family:{FONT};font-size:12px;line-height:1.5;color:{MUTED};text-align:center">{footer}</td></tr>
</table></td></tr></table></body></html>'''
