"""Utilidades para análisis y validación de fechas en expedientes profesionales.

Soporta formatos comunes en hojas de vida (ISO, mes/año, año, nombres de mes en inglés/español,
e indicadores de actualidad como 'Present' o 'Actualidad').
"""

import calendar
from datetime import date, datetime
import re
from typing import Optional, Tuple

CURRENT_INDICATORS = {
    "present",
    "actualidad",
    "current",
    "presente",
    "now",
    "en curso",
    "hoy",
    "ongoing",
}

MONTH_MAP = {
    "ene": 1,
    "enero": 1,
    "jan": 1,
    "january": 1,
    "feb": 2,
    "febrero": 2,
    "february": 2,
    "mar": 3,
    "marzo": 3,
    "march": 3,
    "abr": 4,
    "abril": 4,
    "apr": 4,
    "april": 4,
    "may": 5,
    "mayo": 5,
    "jun": 6,
    "junio": 6,
    "june": 6,
    "jul": 7,
    "julio": 7,
    "july": 7,
    "ago": 8,
    "agosto": 8,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "septiembre": 9,
    "september": 9,
    "oct": 10,
    "octubre": 10,
    "october": 10,
    "nov": 11,
    "noviembre": 11,
    "november": 11,
    "dic": 12,
    "diciembre": 12,
    "dec": 12,
    "december": 12,
}


def is_current_indicator(val: Optional[str]) -> bool:
    """Verifica si el texto representa una posición o estado actual."""
    if not val:
        return False
    return val.strip().lower() in CURRENT_INDICATORS


def _parse_month_name(s: str) -> Optional[Tuple[int, int]]:
    """Intenta extraer año y mes a partir de nombres textuales de meses."""
    # Ej: 'Jan 2020', 'Enero 2020', 'May, 2021'
    m1 = re.match(r"^([a-zA-ZáéíóúÁÉÍÓÚ]+)[\s,]+(\d{4})$", s)
    if m1:
        mon_str, y_str = m1.group(1).lower(), m1.group(2)
        if mon_str in MONTH_MAP:
            return int(y_str), MONTH_MAP[mon_str]

    # Ej: '2020 Jan', '2020 Enero'
    m2 = re.match(r"^(\d{4})[\s,]+([a-zA-ZáéíóúÁÉÍÓÚ]+)$", s)
    if m2:
        y_str, mon_str = m2.group(1), m2.group(2).lower()
        if mon_str in MONTH_MAP:
            return int(y_str), MONTH_MAP[mon_str]

    return None


def parse_flexible_date(date_str: Optional[str], is_end: bool = False) -> Optional[date]:
    """Convierte una cadena de fecha flexible a un objeto date.
    
    Para rangos abiertos ('Present'), retorna None.
    Cuando is_end es True, fechas con precisión de mes o año se expanden
    hasta el último día de dicho periodo para permitir comparaciones inclusivas.
    """
    if not date_str:
        return None

    s = date_str.strip()
    if is_current_indicator(s):
        return None

    # Año solo: '2021'
    m_y = re.match(r"^(\d{4})$", s)
    if m_y:
        y = int(m_y.group(1))
        return date(y, 12, 31) if is_end else date(y, 1, 1)

    # Año y Mes numérico: '2021-05', '2021/05', '2021.05'
    m_ym = re.match(r"^(\d{4})[-/.](\d{1,2})$", s)
    if m_ym:
        y, m = int(m_ym.group(1)), int(m_ym.group(2))
        if not (1 <= m <= 12):
            raise ValueError(f"Mes inválido en fecha: '{date_str}'")
        if is_end:
            _, last_day = calendar.monthrange(y, m)
            return date(y, m, last_day)
        return date(y, m, 1)

    # Mes y Año numérico: '05/2021', '05-2021'
    m_my = re.match(r"^(\d{1,2})[-/.](\d{4})$", s)
    if m_my:
        m, y = int(m_my.group(1)), int(m_my.group(2))
        if not (1 <= m <= 12):
            raise ValueError(f"Mes inválido en fecha: '{date_str}'")
        if is_end:
            _, last_day = calendar.monthrange(y, m)
            return date(y, m, last_day)
        return date(y, m, 1)

    # Nombre de mes y año: 'Mayo 2021', 'Jan 2020'
    text_month = _parse_month_name(s)
    if text_month:
        y, m = text_month
        if is_end:
            _, last_day = calendar.monthrange(y, m)
            return date(y, m, last_day)
        return date(y, m, 1)

    # Año, Mes y Día: '2021-05-15'
    m_ymd = re.match(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})$", s)
    if m_ymd:
        y, m, d = int(m_ymd.group(1)), int(m_ymd.group(2)), int(m_ymd.group(3))
        return date(y, m, d)

    # Día, Mes y Año: '15/05/2021'
    m_dmy = re.match(r"^(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})$", s)
    if m_dmy:
        d, m, y = int(m_dmy.group(1)), int(m_dmy.group(2)), int(m_dmy.group(3))
        return date(y, m, d)

    raise ValueError(f"Formato de fecha no reconocido o inválido: '{date_str}'")


def validate_date_range(
    start_date: Optional[str],
    end_date: Optional[str],
    is_current: bool = False,
    context: str = "periodo",
) -> None:
    """Valida la coherencia de un intervalo temporal (start_date <= end_date)."""
    if is_current and end_date and not is_current_indicator(end_date):
        parsed_end = parse_flexible_date(end_date, is_end=True)
        if parsed_end and parsed_end < date.today():
            raise ValueError(
                f"Conflicto en {context}: is_current es True pero end_date ('{end_date}') está en el pasado."
            )

    if start_date and end_date:
        if is_current_indicator(end_date):
            return
        d_start = parse_flexible_date(start_date, is_end=False)
        d_end = parse_flexible_date(end_date, is_end=True)
        if d_start and d_end and d_start > d_end:
            raise ValueError(
                f"Inconsistencia en {context}: start_date ('{start_date}') no puede ser posterior a end_date ('{end_date}')."
            )
