-- Pandoc filter for the 嘉立创 manual.
--
-- Two jobs:
--   * give every table column a width, so the LaTeX writer emits p{} columns that wrap instead of
--     l columns that run off the page (the BOM tables were the visible overflow);
--   * break inline code that is longer than a word, with seqsplit, so long footprints and file
--     names wrap inside the column rather than past the margin.
--
-- In pandoc's Lua API a column spec is {alignment, width}.

local widths = {
  [2] = {0.32, 0.68},
  [3] = {0.18, 0.34, 0.48},
  [4] = {0.22, 0.20, 0.22, 0.36},
  [5] = {0.30, 0.24, 0.10, 0.05, 0.31},
  [6] = {0.20, 0.06, 0.14, 0.19, 0.10, 0.31},
}

function Table(tbl)
  local w = widths[#tbl.colspecs]
  if #tbl.colspecs == 6 and pandoc.utils.stringify(tbl.head.rows[1].cells[2]) == "子文件夹" then
    w = {0.15, 0.21, 0.14, 0.12, 0.15, 0.23}
  end
  if w then
    for i = 1, #tbl.colspecs do
      tbl.colspecs[i] = {tbl.colspecs[i][1], w[i]}
    end
  end
  return tbl
end

local escapes = {
  ["\\"] = "\\textbackslash{}",
  ["_"] = "\\_",
  ["$"] = "\\$",
  ["%"] = "\\%",
  ["&"] = "\\&",
  ["#"] = "\\#",
  ["{"] = "\\{",
  ["}"] = "\\}",
  ["^"] = "\\textasciicircum{}",
  ["~"] = "\\textasciitilde{}",
}

local function tex_escape(s)
  return (s:gsub("[\\_%$&%#{}^~%%]", function(c) return escapes[c] end))
end

function Code(el)
  if #el.text > 24 then
    return pandoc.RawInline("latex", "\\texttt{\\seqsplit{" .. tex_escape(el.text) .. "}}")
  end
end
