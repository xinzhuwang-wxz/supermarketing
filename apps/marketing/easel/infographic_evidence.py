"""Check a drawing against the submitted data, never against the model's explanation."""

from hashlib import sha256
import json
import re
from pathlib import Path


def count_image(story):
    from .editorial_flow_delivery import _chart

    sources = story.get("sources")
    if not isinstance(sources, list) or not all(isinstance(s, dict) for s in sources):
        raise ValueError("请附制图所用的原文摘录")
    chart = story.get("chart")
    if not isinstance(chart, dict) or type(chart.get("source")) is not int:
        raise ValueError("请从原文中选择图表和来源")
    index = chart["source"]
    if (
        not 0 <= index < len(sources)
        or not isinstance(sources[index].get("url"), str)
        or not sources[index]["url"].strip()
    ):
        raise ValueError("请附图表原文链接")
    # Inspection uses the same pixels as the editorial workflow without writing a draft.
    _, meta = _chart(Path("."), chart, sources, inspect=True)
    return meta


def compare_table(data, original):
    """Compare by column and row identity, allowing coordinated reorderings."""

    def cells(table):
        if not isinstance(table, dict) or not isinstance(table.get("rows"), list):
            raise ValueError("缺少对照原表的分项")
        columns = table.get("columns")
        if (
            not isinstance(columns, list)
            or len(columns) != 2
            or not all(isinstance(c, str) and c.strip() for c in columns)
            or len(set(columns)) != 2
        ):
            raise ValueError("对照原表须明确两栏名称")
        result = {}
        for row in table["rows"]:
            if (
                not isinstance(row, dict)
                or not all(
                    isinstance(row.get(k), str) and row[k].strip()
                    for k in ("label", "unit")
                )
                or not isinstance(row.get("values"), list)
                or len(row["values"]) != 2
                or not all(isinstance(v, str) and v.strip() for v in row["values"])
                or row["label"] in result
            ):
                raise ValueError("对照原表每项须列明唯一名称、单位和两栏原值")
            result[row["label"]] = (
                row["unit"],
                dict(zip(columns, row["values"], strict=True)),
            )
        if not result:
            raise ValueError("请附非空的对照原表")
        return result

    if cells(data) != cells(original):
        raise ValueError("对照图的方案、项目、单位或对应数值与原表不一致，请按原表订正")


_OBJECT = re.compile(r'\{\s*(?=")')
_GRAPHIC_KEY = re.compile(r'"(?:chart|stories|columns|rows|table)"\s*:')


def _count_reference(row):
    if not isinstance(row, dict) or "chart" not in row:
        return False
    chart = row["chart"]
    if "sources" in row or not chart:
        return True
    return isinstance(chart, dict) and bool(
        chart.keys() & {"points", "period", "unit", "denominator", "source"}
    )


def _table_reference(data):
    rows = data.get("rows")
    if isinstance(rows, list) and any(
        isinstance(row, dict) and "values" in row and ("label" in row or "unit" in row)
        for row in rows
    ):
        return True
    # Other modes accept ordinary matrices, including two-column arrays.
    if not isinstance(data.get("columns"), list) or len(data["columns"]) != 2:
        return False
    return not rows or not isinstance(rows, list) or any(isinstance(row, dict) for row in rows)


def _declarations(request):
    """Scan separate JSON objects without decoding every nested brace or copying suffixes."""
    cursor = 0
    duplicates = set()

    def unique(pairs):
        values = {}
        for key, value in pairs:
            if key in values:
                duplicates.add(key)
            values[key] = value
        return values

    decoder = json.JSONDecoder(object_pairs_hook=unique)
    while match := _OBJECT.search(request, cursor):
        start = match.start()
        duplicates.clear()
        try:
            data, cursor = decoder.raw_decode(request, start)
        except json.JSONDecodeError as error:
            cursor = max(match.end(), error.pos)
            if _GRAPHIC_KEY.search(request, start, cursor):
                raise ValueError(
                    "制图资料不完整，请补齐原文、分项或对照原表的 JSON"
                ) from error
            continue
        except RecursionError as error:
            raise ValueError("制图资料层级过深，请只保留原始事件或对照表") from error

        stories = data.get("stories", [data])
        if not isinstance(stories, list):
            if isinstance(stories, dict) and "chart" in stories:
                raise ValueError("请把制图事件放进 stories 列表")
            stories = []
        charts = [row for row in stories if _count_reference(row)]
        if "stories" in data and _count_reference(data):
            raise ValueError("请勿同时提供独立图表和 stories，请明确使用哪一组资料")
        source = data.get("source")
        nested = isinstance(source, dict) and "table" in source
        table = nested or _table_reference(data)
        if not charts and not table:
            continue
        if duplicates or (charts and table):
            raise ValueError("制图资料有重复字段或多种声明，请只提供一份明确的原始资料")
        if cursor - start > 100_000 or len(charts) > 100:
            raise ValueError("制图资料过多，请分批提交，每批至多 10 万字符、100 张图")
        if table:
            if nested and not ("columns" in data or "rows" in data):
                data = source["table"]
            if (
                not isinstance(data, dict)
                or not data.get("columns")
                or not data.get("rows")
            ):
                raise ValueError("请补齐对照原表的两栏名称和每项原值")
        yield charts, data


def check_graphic(request, images, docs):
    """Only the frozen request may establish which original to compare against."""
    declarations = _declarations(request)
    first = next(declarations, None)
    if first is None:
        return None
    if next(declarations, None) is not None:
        raise ValueError(
            "发现多份制图资料，请明确唯一原表，或把多张分项图合并在同一个 stories 列表中"
        )
    charts, data = first
    pngs = [item for item in images if item.get("imageFormat") == "PNG"]
    if charts:
        expected = [count_image(s)["sha256"] for s in charts]
        if sorted(expected) != sorted(item["digest"] for item in pngs):
            raise ValueError(
                "分项图与原文核定的图像不符，请用原时段、标签、单位与总数重新制图"
            )
        return f"已按原文复绘并核对 {len(charts)} 张分项图的数值、单位与原分母"
    if len(pngs) != 1:
        raise ValueError("请附原表对应的单张双方案 PNG")
    stem = Path(pngs[0]["name"]).stem
    record = docs.get(stem + "-制图记录.json")
    html = docs.get(stem + ".html")
    if not record or not html:
        raise ValueError("请同时交付原表对应的同名 HTML 和制图记录")
    evidence = json.loads(record)
    from skills.builtin.infographic.scripts.comparison_html import render_html

    table = evidence.get("table")
    compare_table(table, data)
    if isinstance(data.get("source"), dict) and "table" in data["source"]:
        compare_table(table, data["source"]["table"])
    if render_html(dict(table, source=evidence["source"])).encode() != html:
        raise ValueError("对照页内容与制图记录不一致，请按原表重新制图")
    if (
        evidence.get("pngSha256") != pngs[0]["digest"]
        or evidence.get("htmlSha256") != sha256(html).hexdigest()
    ):
        raise ValueError("制图记录与图片或对照页不一致，请重做核对")
    return "已逐项核对原表的方案、标签、单位与原值，并核对制图记录中的文件摘要"
