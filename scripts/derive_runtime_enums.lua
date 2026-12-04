-- derive_runtime_enums.lua — re-derive tests/fixtures/runtime-enums-0.47.05-r8.json
-- from live DF 0.47.05 + DFHack 0.47.05-r8 on a scratch fort.
--
-- Usage (from a scratch DF copy, never the live fort):
--   DFHACK_PORT=<rpc port> ./dfhack-run lua \
--     '_G.ENUMS_OUT=[[/tmp/runtime-enums-0.47.05-r8.json]] dofile("scripts/derive_runtime_enums.lua")'
-- with the repo scripts/ dir reachable by that path (absolute path
-- also works). The _G. prefix matters: a bare assignment in the
-- lua-command chunk lands in the chunk's sandbox env and a dofile'd
-- script never sees it. ENUMS_OUT defaults to
-- "runtime-enums-0.47.05-r8.json" in the DF working directory.
-- _G.ENUMS_VERIFIED overrides the date (default: today's host
-- date, YYYY-MM-DD).
--
-- Method (the fix for the 2026-11-25 +1 shift): enumerate each enum
-- via numeric index from _first_item to _last_item (pairs() does NOT
-- work on DFHack enum objects) and place each name at list position
-- == its LIVE value, so fixture[i] is the name whose live value is
-- i and a forward lookup df.<enum>.<name> agrees exactly. Two
-- consequences the old derivation got wrong:
--   * Values below 0 have no JSON index: every enum whose
--     _first_item is -1 carries a NONE (job_type, building_type,
--     item_type, profession, unit_labor, job_skill) or Remove
--     (stockpile_category) at live -1. The old derivation appended
--     it as the first list element, at JSON index 0, shifting every
--     later entry +1 vs its live value (WeaveCloth 117 vs live 116,
--     ConstructSlab 213 vs live 212, ...). Those entries are
--     omitted here (their names are printed for the record) — a
--     JSON list cannot hold index -1.
--   * Enum gaps (a live value with no name — job_type has four:
--     41, 112, 124, 150) become JSON null, so later indices stay
--     aligned. The old layout shifted the nulls +1 with the rest.
-- Sections whose _first_item is 0 (workshop_type, furnace_type,
-- trap_type) were already index-correct; trap_type was additionally
-- truncated to ["Lever"] — the live enum has six entries.
--
-- Live-enum backing per fixture section (stockpile_flags is the
-- odd one: there is no df.stockpile_flags in DFHack r8; the 20
-- names are df.stockpile_category, Remove -1 .. Custom 18).
--
-- Self-check: after building each list, every emitted name is
-- forward-looked-up and must equal its list index; the script
-- aborts on any mismatch, so a written file is internally
-- consistent with the live forward lookups by construction.
-- Cross-checks against the harness's pinned live ids (the nine
-- clothing ids, the two slab ids, PullLever, PrepareMeal,
-- MakeCrafts, LinkBuildingToTrigger, SLAB) are printed, not
-- asserted — the fixture must follow the game, not the pins.

local OUT_PATH = ENUMS_OUT or "runtime-enums-0.47.05-r8.json"
local VERIFIED = ENUMS_VERIFIED or os.date("%Y-%m-%d")
assert(VERIFIED:match("^%d%d%d%d%-%d%d%-%d%d$") ~= nil,
  "VERIFIED must be YYYY-MM-DD, got " .. tostring(VERIFIED))

-- fixture section -> live df.* enum object
local SECTIONS = {
  {"job_types", df.job_type},
  {"workshop_types", df.workshop_type},
  {"furnace_types", df.furnace_type},
  {"building_types", df.building_type},
  {"item_types", df.item_type},
  {"profession_types", df.profession},
  {"stockpile_flags", df.stockpile_category},
  {"unit_labors", df.unit_labor},
  {"job_skills", df.job_skill},
  {"trap_type", df.trap_type},
}

local function json_escape(s)
  return (s:gsub('[%z\1-\31\\"]', function(c)
    if c == '"' then return '\\"'
    elseif c == '\\' then return '\\\\'
    elseif c == '\n' then return '\\n'
    elseif c == '\r' then return '\\r'
    elseif c == '\t' then return '\\t'
    else return string.format('\\u%04x', c:byte()) end
  end))
end

local function derive(section, enum_obj)
  assert(enum_obj ~= nil, "live enum missing for " .. section)
  local first = enum_obj._first_item
  local last = enum_obj._last_item
  local list = {}
  local neg = nil
  for i = first, last do
    local name = enum_obj[i]
    if i < 0 then
      -- Live -1 (NONE / Remove): no JSON index; record the name.
      neg = name
    elseif name == nil then
      list[i + 1] = false -- placeholder: JSON null at a gap
    else
      list[i + 1] = name
    end
  end
  -- Self-check: every emitted name forward-looks-up to its index.
  for idx, name in ipairs(list) do
    if name ~= false then
      local live = enum_obj[name]
      assert(live == idx - 1,
        section .. "[" .. (idx - 1) .. "]=" .. name ..
        " but live forward lookup is " .. tostring(live))
    end
  end
  print(string.format("DERIVE %s first=%d last=%d neg1=%s entries=%d",
    section, first, last, tostring(neg), last + 1))
  return list, neg
end

-- Write the fixture in the established format: indent-1 JSON
-- (one entry per line, keys at one space, entries at two,
-- no trailing newline), so the diff against the old fixture
-- shows only the changed entries.
local parts = {}
parts[#parts + 1] = "{"
local source =
  "live DF 0.47.05 + DFHack 0.47.05-r8, enumerated via numeric " ..
  "index from _first_item to _last_item (pairs() does NOT work " ..
  "on DFHack enum objects); list index is the live value, null " ..
  "marks enum gaps; values below 0 (NONE / Remove, live -1) " ..
  "have no list index and are omitted " ..
  "(scripts/derive_runtime_enums.lua)"
parts[#parts + 1] = ' "source": "' .. json_escape(source) .. '",'
parts[#parts + 1] = ' "verified": "' .. json_escape(VERIFIED) .. '",'

for n, spec in ipairs(SECTIONS) do
  local section, enum_obj = spec[1], spec[2]
  local list = derive(section, enum_obj)
  local comma = (n < #SECTIONS) and "," or ""
  parts[#parts + 1] = ' "' .. section .. '": ['
  for idx = 1, #list do
    local item
    if list[idx] == false then item = "null"
    else item = '"' .. json_escape(list[idx]) .. '"' end
    local sep = (idx < #list) and "," or ""
    parts[#parts + 1] = "  " .. item .. sep
  end
  parts[#parts + 1] = " ]" .. comma
end
parts[#parts + 1] = "}"

local fh, err = io.open(OUT_PATH, "w")
assert(fh ~= nil, "cannot write " .. OUT_PATH .. ": " .. tostring(err))
fh:write(table.concat(parts, "\n"))
fh:close()
print("DERIVE wrote " .. OUT_PATH)

-- Cross-checks (printed, not asserted): the harness's pinned live ids.
local checks = {
  {"job_type", "WeaveCloth"}, {"job_type", "MakeShoes"},
  {"job_type", "MakeArmor"}, {"job_type", "MakePants"},
  {"job_type", "MakeGloves"}, {"job_type", "MakeHelm"},
  {"job_type", "ConstructQuern"}, {"job_type", "ConstructMillstone"},
  {"job_type", "ConstructMechanisms"}, {"job_type", "ConstructSlab"},
  {"job_type", "EngraveSlab"}, {"job_type", "MakeCrafts"},
  {"job_type", "PrepareMeal"}, {"job_type", "PullLever"},
  {"job_type", "LinkBuildingToTrigger"}, {"job_type", "Dig"},
  {"job_type", "CarveFortification"}, {"job_type", "NONE"},
  {"item_type", "SLAB"}, {"item_type", "NONE"},
  {"building_type", "Trap"}, {"workshop_type", "Carpenters"},
  {"furnace_type", "Custom"}, {"profession", "MINER"},
  {"unit_labor", "MINE"}, {"job_skill", "MINING"},
  {"stockpile_category", "Remove"}, {"stockpile_category", "Custom"},
  {"trap_type", "Lever"}, {"trap_type", "TrackStop"},
}
for _, c in ipairs(checks) do
  print("FWD " .. c[1] .. "." .. c[2] .. " = " .. tostring(df[c[1]][c[2]]))
end
print("DERIVE-DONE")
