//! Drawing commands verified against the SolidCraft 0.61 registry.
use super::*;

fn fields(v: &Value, allowed: &[&str], what: &str) -> Result<(), String> {
    let obj = v
        .as_object()
        .ok_or_else(|| format!("{what}: expected object"))?;
    for key in obj.keys() {
        if !allowed.contains(&key.as_str()) {
            return Err(format!("{what}: unsupported drawing field {key}"));
        }
    }
    Ok(())
}
fn text<'a>(v: &'a Value, key: &str, what: &str) -> Result<&'a str, String> {
    str_of(v, key)
        .filter(|s| !s.trim().is_empty())
        .ok_or_else(|| format!("{what}: missing {key}"))
}

pub(super) fn commands(d: &Value) -> Result<Vec<Value>, String> {
    fields(
        d,
        &["name", "projection", "source_model", "sheets", "refusals"],
        "drawing",
    )?;
    if let Some(refusals) = d.get("refusals") {
        if refusals
            .as_array()
            .ok_or("drawing: refusals must be an array")?
            .len()
            > 0
        {
            return Err(format!("drawing: source refusals {refusals}"));
        }
    }
    let name = text(d, "name", "drawing")?;
    let source = text(d, "source_model", name)?;
    let projection = text(d, "projection", name)?;
    if !["first", "third"].contains(&projection) {
        return Err(format!(
            "{name}: unsupported drawing projection {projection}"
        ));
    }
    let sheets = d["sheets"]
        .as_array()
        .filter(|s| !s.is_empty())
        .ok_or("drawing: sheets must be a nonempty array")?;
    let mut commands = Vec::new();
    let mut names = HashSet::new();
    for (i, sheet) in sheets.iter().enumerate() {
        fields(
            sheet,
            &["name", "width_mm", "height_mm", "views", "dimensions"],
            "drawing sheet",
        )?;
        let sheet_name = text(sheet, "name", "drawing sheet")?;
        if !names.insert(sheet_name) {
            return Err(format!("drawing sheet {sheet_name}: duplicate name"));
        }
        let w = need_num(sheet, "width_mm", sheet_name)?;
        let h = need_num(sheet, "height_mm", sheet_name)?;
        if !w.is_finite() || !h.is_finite() || w <= 0.0 || h <= 0.0 || w > 5000.0 || h > 5000.0 {
            return Err(format!("{sheet_name}: invalid drawing paper dimensions"));
        }
        let size = json!({"custom":{"sides_mm":[w.min(h), w.max(h)]}});
        let orientation = if w >= h { "landscape" } else { "portrait" };
        if i == 0 {
            let mut params = json!({"name": name, "projection": projection, "units":"mm", "first_sheet_name":sheet_name,
                "first_sheet_paper":{"size":size,"orientation":orientation}, "omit_first_sheet_title_block":true});
            if source != "current" {
                params["source"] = json!(source);
            }
            commands.push(cmd("drawing.create", params));
        } else {
            commands.push(cmd(
                "drawing.sheet.add",
                json!({"name":sheet_name,"size":size,"orientation":orientation,"title_block":null}),
            ));
        }
        let views = sheet["views"]
            .as_array()
            .ok_or_else(|| format!("{sheet_name}: views must be an array"))?;
        let mut view_names = HashSet::new();
        for view in views {
            let n = text(view, "name", sheet_name)?;
            let kind = text(view, "kind", n)?;
            if source != "current" {
                return Err(format!("{sheet_name}/{n}: linked drawing source views refused; SolidCraft cannot read a linked design (#3890)"));
            }
            if kind != "base" {
                return Err(format!("{sheet_name}/{n}: drawing view {kind} refused; dependent views require generated parent IDs; other view kinds have no shared mapping"));
            }
            fields(
                view,
                &[
                    "name",
                    "kind",
                    "source_model",
                    "orientation",
                    "scale",
                    "position_mm",
                ],
                n,
            )?;
            if !view_names.insert(n) {
                return Err(format!("{sheet_name}/{n}: duplicate view name"));
            }
            if text(view, "source_model", n)? != source {
                return Err(format!("{sheet_name}/{n}: drawing source model mismatch"));
            }
            let orientation = text(view, "orientation", n)?;
            if ![
                "front",
                "back",
                "top",
                "bottom",
                "left",
                "right",
                "iso",
                "iso_front_right",
                "iso_front_left",
                "iso_back_right",
                "iso_back_left",
            ]
            .contains(&orientation)
            {
                return Err(format!(
                    "{n}: unsupported drawing orientation {orientation}"
                ));
            }
            let scale = text(view, "scale", n)?;
            let parts: Vec<_> = scale.split(':').collect();
            let nums: Vec<f64> = parts.iter().filter_map(|p| p.parse::<f64>().ok()).collect();
            if nums.len() != 2
                || nums.iter().any(|n| !n.is_finite() || *n <= 0.0)
                || nums[0] / nums[1] < 0.00001
                || nums[0] / nums[1] > 1000.0
            {
                return Err(format!("{n}: invalid drawing scale {scale}"));
            }
            let pos = view["position_mm"]
                .as_array()
                .filter(|p| {
                    p.len() == 2
                        && p.iter()
                            .all(|v| v.as_f64().is_some_and(|n| n.is_finite() && n.abs() < 1e9))
                })
                .ok_or_else(|| format!("{n}: invalid drawing position_mm"))?;
            commands.push(cmd(
                "drawing.view.base",
                json!({"sheet":sheet_name,"view":orientation,"scale":scale,"position_mm":pos}),
            ));
        }
        let dims = sheet["dimensions"]
            .as_array()
            .ok_or_else(|| format!("{sheet_name}: dimensions must be an array"))?;
        if let Some(dim) = dims.first() {
            return Err(format!("{sheet_name}/{}: drawing dimension {} refused; associative dimensions require generated view IDs", str_of(dim,"name").unwrap_or("unnamed dimension"), str_of(dim,"kind").unwrap_or("unknown")));
        }
    }
    Ok(commands)
}
