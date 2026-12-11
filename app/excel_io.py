"""Dynamic Excel template generation and upload parsing/validation."""

from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
from io import BytesIO
from typing import Any

from openpyxl import Workbook, load_workbook
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation

from app.validator import split_worker_names, validate_and_build_record

SHEET_PROD = "生产工录入"
SHEET_LOAD = "装卸工录入"
SHEET_DICT = "_系统字典"

PROD_HEADERS = ["日期", "班次", "机子型号", "工人姓名", "产品名称", "吨数", "备注"]
LOAD_HEADERS = ["日期", "装货或卸货", "工人姓名", "产品名称", "数量或吨数", "备注"]

_MAX_TEMPLATE_ROWS = 200
_Q2 = Decimal("0.01")
_Q4 = Decimal("0.0001")


def _style_header(ws: Any, headers: list[str], widths: list[int]) -> None:
    header_fill = PatternFill(start_color="2563EB", end_color="2563EB", fill_type="solid")
    header_font = Font(bold=True, color="FFFFFF", size=11)
    for idx, title in enumerate(headers, start=1):
        cell = ws.cell(row=1, column=idx, value=title)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")
        col_letter = cell.column_letter
        ws.column_dimensions[col_letter].width = widths[idx - 1]
    ws.row_dimensions[1].height = 26
    ws.freeze_panes = "A2"
    ws.column_dimensions["A"].number_format = "yyyy-mm-dd"


def _add_list_validation(
    ws: Any, col_range: str, dict_col: str, item_count: int, *, allow_blank: bool
) -> None:
    if item_count <= 0:
        return
    formula = f"'{SHEET_DICT}'!${dict_col}$2:${dict_col}${item_count + 1}"
    dv = DataValidation(
        type="list",
        formula1=formula,
        allow_blank=allow_blank,
        showDropDown=False,
    )
    dv.error = "请从下拉列表中选择系统允许的选项"
    dv.errorTitle = "无效选项"
    ws.add_data_validation(dv)
    dv.add(col_range)


def generate_template_bytes(options_form: dict[str, Any]) -> bytes:
    """Generate a dynamic 3-sheet .xlsx template from live /api/options/form."""
    opts = options_form.get("options") or {}
    prods = options_form.get("products") or {}

    shifts = [str(x) for x in (opts.get("shifts") or []) if x]
    machines = [str(x) for x in (opts.get("machine_models") or []) if x]
    workers = [str(x) for x in (opts.get("worker_names") or []) if x]
    prod_items = [p for p in (prods.get("production") or []) if p.get("name")]
    load_items = [p for p in (prods.get("loading") or []) if p.get("name")]
    load_unload_opts = ["装货", "卸货"]

    wb = Workbook()

    # Sheet 1: 生产工录入
    ws_prod = wb.active
    ws_prod.title = SHEET_PROD
    _style_header(ws_prod, PROD_HEADERS, [14, 14, 14, 34, 36, 12, 24])
    ws_prod["A1"].comment = Comment("格式：YYYY-MM-DD（如 2026-12-04）", "计件助手")
    ws_prod["D1"].comment = Comment(
        "多名工人用顿号「、」或逗号分隔，请勿加下拉锁；参考名单见隐藏表 _系统字典",
        "计件助手",
    )

    # Sheet 2: 装卸工录入
    ws_load = wb.create_sheet(title=SHEET_LOAD)
    _style_header(ws_load, LOAD_HEADERS, [14, 14, 34, 38, 14, 26])
    ws_load["A1"].comment = Comment("格式：YYYY-MM-DD（如 2026-12-04）", "计件助手")
    ws_load["C1"].comment = Comment(
        "多名工人用顿号「、」或逗号分隔，请勿加下拉锁；参考名单见隐藏表 _系统字典",
        "计件助手",
    )

    # Sheet 3: _系统字典 (hidden & read-only protected)
    ws_dict = wb.create_sheet(title=SHEET_DICT)
    dict_headers = [
        "班次",
        "机子型号",
        "生产产品",
        "装卸产品",
        "装货或卸货",
        "工人姓名（参考）",
        "生产单价（系统实时）",
        "装卸单价（系统实时）",
    ]
    for idx, h in enumerate(dict_headers, start=1):
        ws_dict.cell(row=1, column=idx, value=h)

    for i, val in enumerate(shifts, start=2):
        ws_dict.cell(row=i, column=1, value=val)
    for i, val in enumerate(machines, start=2):
        ws_dict.cell(row=i, column=2, value=val)
    for i, p in enumerate(prod_items, start=2):
        ws_dict.cell(row=i, column=3, value=str(p["name"]))
        ws_dict.cell(row=i, column=7, value=float(p["unit_price"]))
    for i, p in enumerate(load_items, start=2):
        ws_dict.cell(row=i, column=4, value=str(p["name"]))
        ws_dict.cell(row=i, column=8, value=float(p["unit_price"]))
    for i, val in enumerate(load_unload_opts, start=2):
        ws_dict.cell(row=i, column=5, value=val)
    for i, val in enumerate(workers, start=2):
        ws_dict.cell(row=i, column=6, value=val)

    ws_dict.sheet_state = "hidden"
    ws_dict.protection.sheet = True

    # Single-select dropdowns ONLY (strictly NO dropdown on worker name columns!)
    _add_list_validation(ws_prod, f"B2:B{_MAX_TEMPLATE_ROWS}", "A", len(shifts), allow_blank=False)
    _add_list_validation(ws_prod, f"C2:C{_MAX_TEMPLATE_ROWS}", "B", len(machines), allow_blank=True)
    _add_list_validation(ws_prod, f"E2:E{_MAX_TEMPLATE_ROWS}", "C", len(prod_items), allow_blank=False)

    _add_list_validation(ws_load, f"B2:B{_MAX_TEMPLATE_ROWS}", "E", len(load_unload_opts), allow_blank=False)
    _add_list_validation(ws_load, f"D2:D{_MAX_TEMPLATE_ROWS}", "D", len(load_items), allow_blank=False)

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _is_empty_row(row_vals: tuple[Any, ...]) -> bool:
    return all(v is None or (isinstance(v, str) and not v.strip()) for v in row_vals)


def _cell_str(v: Any) -> str:
    return "" if v is None else str(v).strip()


def _cell_raw_str(v: Any) -> str:
    """Keep internal spaces intact for exact product matching."""
    return "" if v is None else str(v)


def _check_headers(ws: Any, expected: list[str], sheet_name: str) -> None:
    actual = [_cell_str(ws.cell(row=1, column=i).value) for i in range(1, len(expected) + 1)]
    if actual != expected:
        raise ValueError(
            f"工作表「{sheet_name}」表头不匹配，请使用系统最新下载的标准模板（期望：{' / '.join(expected)}）"
        )


def parse_and_validate_excel(
    file_bytes: bytes, options_form: dict[str, Any]
) -> dict[str, Any]:
    """Parse an uploaded .xlsx workbook and validate every non-empty row."""
    try:
        wb = load_workbook(BytesIO(file_bytes), data_only=True)
    except Exception as exc:
        raise ValueError("无法读取 Excel 文件，请确认上传的是有效的 .xlsx 文件") from exc

    has_prod = SHEET_PROD in wb.sheetnames
    has_load = SHEET_LOAD in wb.sheetnames
    if not has_prod and not has_load:
        raise ValueError(
            f"Excel 中未找到「{SHEET_PROD}」或「{SHEET_LOAD}」工作表，请使用标准模板"
        )

    rows_out: list[dict[str, Any]] = []
    valid_tonnage = Decimal("0.0000")
    valid_wage = Decimal("0.00")
    valid_count = 0
    error_count = 0

    if has_prod:
        ws = wb[SHEET_PROD]
        _check_headers(ws, PROD_HEADERS, SHEET_PROD)
        for row_idx, raw_row in enumerate(
            ws.iter_rows(min_row=2, max_col=len(PROD_HEADERS), values_only=True), start=2
        ):
            if _is_empty_row(raw_row):
                continue
            date_cell, shift_cell, machine_cell, workers_cell, prod_cell, ton_cell, remark_cell = raw_row
            workers_list, dups = split_worker_names(workers_cell)
            extra_warns = [f"工人「{d}」重复出现，已自动去重" for d in dups]

            res = validate_and_build_record(
                worker_type="production",
                work_date_raw=date_cell,
                worker_names=workers_list,
                product_name=_cell_raw_str(prod_cell),
                tonnage_raw=ton_cell,
                options_form=options_form,
                shift=_cell_str(shift_cell),
                machine_model=_cell_str(machine_cell),
                common_remark="",
                line_remark=_cell_str(remark_cell),
                extra_warnings=extra_warns,
            )
            if res["valid"]:
                valid_count += 1
                p = res["preview"]
                valid_tonnage += Decimal(p["tonnage"])
                valid_wage += Decimal(p["total_wage"])
            else:
                error_count += 1

            rows_out.append(
                {
                    "sheet": SHEET_PROD,
                    "row_num": row_idx,
                    "worker_type": "production",
                    "raw": {
                        "work_date": _cell_str(date_cell),
                        "shift": _cell_str(shift_cell),
                        "machine_model": _cell_str(machine_cell),
                        "worker_names": _cell_str(workers_cell),
                        "product": _cell_str(prod_cell),
                        "tonnage": _cell_str(ton_cell),
                        "remark": _cell_str(remark_cell),
                    },
                    "valid": res["valid"],
                    "errors": res["errors"],
                    "warnings": res["warnings"],
                    "payload": res["payload"],
                    "preview": res["preview"],
                }
            )

    if has_load:
        ws = wb[SHEET_LOAD]
        _check_headers(ws, LOAD_HEADERS, SHEET_LOAD)
        for row_idx, raw_row in enumerate(
            ws.iter_rows(min_row=2, max_col=len(LOAD_HEADERS), values_only=True), start=2
        ):
            if _is_empty_row(raw_row):
                continue
            date_cell, lu_cell, workers_cell, prod_cell, ton_cell, remark_cell = raw_row
            workers_list, dups = split_worker_names(workers_cell)
            extra_warns = [f"工人「{d}」重复出现，已自动去重" for d in dups]

            res = validate_and_build_record(
                worker_type="loading",
                work_date_raw=date_cell,
                worker_names=workers_list,
                product_name=_cell_raw_str(prod_cell),
                tonnage_raw=ton_cell,
                options_form=options_form,
                load_unload=_cell_str(lu_cell),
                common_remark="",
                line_remark=_cell_str(remark_cell),
                extra_warnings=extra_warns,
            )
            if res["valid"]:
                valid_count += 1
                p = res["preview"]
                valid_tonnage += Decimal(p["tonnage"])
                valid_wage += Decimal(p["total_wage"])
            else:
                error_count += 1

            rows_out.append(
                {
                    "sheet": SHEET_LOAD,
                    "row_num": row_idx,
                    "worker_type": "loading",
                    "raw": {
                        "work_date": _cell_str(date_cell),
                        "load_unload": _cell_str(lu_cell),
                        "worker_names": _cell_str(workers_cell),
                        "product": _cell_str(prod_cell),
                        "tonnage": _cell_str(ton_cell),
                        "remark": _cell_str(remark_cell),
                    },
                    "valid": res["valid"],
                    "errors": res["errors"],
                    "warnings": res["warnings"],
                    "payload": res["payload"],
                    "preview": res["preview"],
                }
            )

    return {
        "total_rows": len(rows_out),
        "valid_count": valid_count,
        "error_count": error_count,
        "can_preview_all": len(rows_out) > 0 and error_count == 0,
        "rows": rows_out,
        "valid_summary": {
            "count": valid_count,
            "total_tonnage": str(valid_tonnage.quantize(_Q4, rounding=ROUND_HALF_UP)),
            "total_wage": str(valid_wage.quantize(_Q2, rounding=ROUND_HALF_UP)),
        },
    }
