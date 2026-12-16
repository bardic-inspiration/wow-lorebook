-- Convert QuestieDB's Forever export and Questie's zone lookups to JSON Lines.
-- Usage: lua5.1 scripts/export_questie.lua <sources-dir> <out-dir>
--   <sources-dir> holds Questie/ and QuestieDB/ checkouts (see scripts/fetch_sources.sh), with
--   QuestieDB/tools/export-forever.lua already run.
-- Every Lua table becomes a JSON object with string keys, so nil holes and sparse zone maps
-- survive exactly; the Python ingest reads fields by index.

local src, out = arg[1], arg[2]
assert(src and out, "usage: export_questie.lua <sources-dir> <out-dir>")
os.execute('mkdir -p "' .. out .. '"')

local function jsonString(s)
    s = s:gsub('[%c"\\]', function(c)
        local map = { ['"'] = '\\"', ['\\'] = '\\\\', ['\n'] = '\\n', ['\r'] = '\\r', ['\t'] = '\\t' }
        return map[c] or string.format("\\u%04x", c:byte())
    end)
    return '"' .. s .. '"'
end

local function encode(v)
    local t = type(v)
    if t == "nil" then return "null"
    elseif t == "boolean" then return tostring(v)
    elseif t == "number" then
        if v ~= v or v == math.huge or v == -math.huge then return "null" end
        if v % 1 == 0 and math.abs(v) < 2 ^ 53 then return string.format("%d", v) end
        return string.format("%.10g", v)
    elseif t == "string" then return jsonString(v)
    elseif t == "table" then
        local keys = {}
        for k in pairs(v) do keys[#keys + 1] = k end
        table.sort(keys, function(a, b)
            if type(a) == type(b) then return a < b end
            return type(a) == "number"
        end)
        local parts = {}
        for _, k in ipairs(keys) do
            parts[#parts + 1] = jsonString(tostring(k)) .. ":" .. encode(v[k])
        end
        return "{" .. table.concat(parts, ",") .. "}"
    end
    return "null"
end

local function writeEntities(name, entities)
    local ids = {}
    for id in pairs(entities) do ids[#ids + 1] = id end
    table.sort(ids)
    local f = assert(io.open(out .. "/" .. name .. ".jsonl", "w"))
    for _, id in ipairs(ids) do
        f:write('{"id":', string.format("%d", id), ',"row":', encode(entities[id]), "}\n")
    end
    f:close()
    print(string.format("%s: %d rows", name, #ids))
end

-- 1. Entities from QuestieDB's combined Forever export.
local combined = src .. "/QuestieDB/src/corrections/Forever/combined/"
for _, kind in ipairs({ "Quest", "Npc", "Item", "Object" }) do
    local entities = dofile(combined .. "forever" .. kind .. "DB.lua")
    writeEntities(kind:lower(), entities)
end

-- 2. Zone lookups. A permissive QuestieLoader stand-in gives each module an empty table.
local modules = {}
QuestieLoader = {
    ImportModule = function(_, n) modules[n] = modules[n] or { private = {} }; return modules[n] end,
    CreateModule = function(_, n) modules[n] = modules[n] or { private = {} }; return modules[n] end,
}
local l10n = QuestieLoader:ImportModule("l10n")
local Expansions = QuestieLoader:ImportModule("Expansions")
Expansions.Era, Expansions.Tbc, Expansions.Wotlk, Expansions.Cata, Expansions.MoP = 1, 2, 3, 4, 5
Expansions.Current = 1
dofile(src .. "/Questie/Localization/lookups/lookupZones.lua")

-- QuestieDB's zone symbols, used by instanceIdToAreaId.lua.
local Lib = { Enum = {} }
assert(loadfile(src .. "/QuestieDB/src/corrections/enum/zones.lua"))("QuestieDB", Lib)
local ZoneDB = QuestieLoader:ImportModule("ZoneDB")
ZoneDB.zoneIDs = Lib.Enum.zoneIDs

local zoneDir = src .. "/QuestieDB/support/Forever/Zones/"
for _, f in ipairs({ "areaIdToUiMapId", "uiMapIdToAreaId", "instanceIdToAreaId", "subZoneToParentZone" }) do
    dofile(zoneDir .. f .. ".lua")
end
local function unwrap(v)
    if type(v) == "string" then return assert(loadstring(v))() end
    return v
end
local zones = {
    continentLookup = l10n.continentLookup,
    zoneLookup = l10n.zoneLookup,
    areaIdToUiMapId = unwrap(ZoneDB.private.areaIdToUiMapId),
    areaIdToUiMapIdOverride = unwrap(ZoneDB.private.areaIdToUiMapIdOverride),
    uiMapIdToAreaId = unwrap(ZoneDB.private.uiMapIdToAreaId),
    uiMapIdToAreaIdOverride = unwrap(ZoneDB.private.uiMapIdToAreaIdOverride),
    instanceIdToAreaId = ZoneDB.instanceIdToAreaId,
    subZoneToParentZone = unwrap(ZoneDB.private.subZoneToParentZone),
    subZoneToParentZoneOverride = unwrap(ZoneDB.private.subZoneToParentZoneOverride),
}
local f = assert(io.open(out .. "/zones.json", "w"))
f:write(encode(zones), "\n")
f:close()
print("zones.json written")
