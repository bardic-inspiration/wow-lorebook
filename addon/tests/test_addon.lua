-- Offline tests for the WoW Lorebook addon. Run from the repo root:
--   lua5.1 addon/tests/test_addon.lua [frames_out.txt]
-- Loads Protocol.lua and Core.lua against a mocked WoW API, checks the encoder, drives
-- events and slash commands, and writes the rendered frames (hex, one per line) so the
-- Python test suite can decode them (Lua -> pixels -> Python round trip).

local ADDON_DIR = "addon/WoWLorebook/"
local outPath = arg and arg[1]

local failures, passes = 0, 0
local function check(cond, msg)
    if cond then passes = passes + 1 else failures = failures + 1; print("FAIL: " .. msg) end
end
local function eq(a, b, msg) check(a == b, msg .. " (got " .. tostring(a) .. ", want " .. tostring(b) .. ")") end

------------------------------------------------------------------------
-- Protocol unit tests
------------------------------------------------------------------------
local ns = {}
assert(loadfile(ADDON_DIR .. "Protocol.lua"))("WoWLorebook", ns)
local P = ns.Protocol

eq(P.crc32("123456789"), 0xCBF43926, "crc32 check value")
eq(P.crc32(""), 0, "crc32 empty")
eq(P.crc32("Lakeshire"), P.crc32("Lakeshire"), "crc32 deterministic")
local digits = {}
for i = 1, 9 do digits[i] = ("123456789"):byte(i) end
eq(P.crc16(digits, 9), 0x29B1, "crc16/ccitt-false check value")

eq(P.parseNpcId("Creature-0-1465-0-2105-448-000043F59F"), 448, "npc id from creature guid")
eq(P.parseNpcId("Vehicle-0-3886-530-4-22510-0000052A6B"), 22510, "npc id from vehicle guid")
eq(P.parseNpcId("Player-1234-0ABCDEF0"), 0, "player guid gives 0")
eq(P.parseNpcId("Pet-0-1465-0-2105-416-0100A9B2C3"), 0, "pet guid gives 0")
eq(P.parseNpcId(nil), 0, "nil guid gives 0")

eq(P.encodeAction(5, 2), 0x52, "action byte")
eq(P.encodeAction(16, 1), 0x01, "counter wraps")
eq(P.unit16(1), 65535, "unit16 max")
eq(P.unit16(-3), 0, "unit16 clamps low")
eq(P.unit16(0 / 0), 0, "unit16 NaN")

local frame = P.packFrame({
    counter = 3, mode = 1, uiMapID = 1433, instanceID = 0, playerX = 0.5, playerY = 0.25,
    subzoneHash = 0xDEADBEEF, npcId = 344, cursorX = 1, cursorY = 0,
    quests = { 20, 97279, 16777215 }, flags = 2,
})
eq(#frame, 87, "frame length")
eq(frame[1] * 65536 + frame[2] * 256 + frame[3], 0xAA55FF, "header")
eq(frame[4], 0x31, "action")
eq(frame[5] * 256 + frame[6], 1433, "map id")
eq(frame[9] * 256 + frame[10], 32768, "player x")
eq(frame[13], 0xDE, "subzone hash msb")
eq(frame[16], 0xEF, "subzone hash lsb")
eq(frame[20], 344 % 256, "npc id lsb")
eq(frame[21] * 256 + frame[22], 65535, "cursor x")
eq(frame[25] * 65536 + frame[26] * 256 + frame[27], 20, "quest 1")
eq(frame[28] * 65536 + frame[29] * 256 + frame[30], 97279, "quest 2 (>65535)")
eq(frame[85], 0x12, "version + flags")
eq(frame[86] * 256 + frame[87], P.crc16(frame, 85), "trailing crc16")
eq(#P.toCells(frame), 29, "29 cells")

------------------------------------------------------------------------
-- Mocked WoW environment for Core.lua
------------------------------------------------------------------------
local textures = {}
local eventFrame, stripFrame
local chat = {}

local function newRegion()
    local r = {}
    setmetatable(r, { __index = function() return function() end end })
    return r
end

function CreateFrame(_, name)
    local f = newRegion()
    f.scripts, f.events, f.textures = {}, {}, {}
    f.SetScript = function(self, k, fn) self.scripts[k] = fn end
    f.RegisterEvent = function(self, e) self.events[e] = true end
    f.CreateTexture = function(self)
        local t = newRegion()
        t.SetColorTexture = function(tt, r, g, b) tt.rgb = { r, g, b } end
        self.textures[#self.textures + 1] = t
        return t
    end
    if name == "WoWLorebookStrip" then stripFrame = f elseif not name then eventFrame = eventFrame or f end
    return f
end

UIParent = { GetEffectiveScale = function() return 0.8 end }
function GetPhysicalScreenSize() return 2560, 1440 end
function GetScreenWidth() return 2560 / 1.5 / 0.8 end
function GetScreenHeight() return 1440 / 1.5 / 0.8 end
function GetCursorPosition() return 2560 / 1.5 * 0.25, 1440 / 1.5 * 0.75 end -- x 25%, y 25% from top

local world = {
    map = 1433, x = 0.312, y = 0.654, instanceType = "none", instanceID = 0,
    subzone = "Lakeshire", targetGuid = "Creature-0-1465-0-2105-344-000043F59F",
    combat = false, secretGuid = false,
    quests = { { isHeader = true, title = "Redridge Mountains" }, { questID = 20 }, { questID = 19 },
        { questID = 97279 }, { questID = 125, isHidden = true } },
}
C_Map = {
    GetBestMapForUnit = function() return world.map end,
    GetPlayerMapPosition = function()
        if world.instanceType ~= "none" then return nil end
        return { GetXY = function() return world.x, world.y end }
    end,
}
function GetInstanceInfo()
    return "Instance", world.instanceType, 1, "Normal", 5, 0, false, world.instanceID
end
function GetSubZoneText() return world.subzone end
function UnitExists() return world.targetGuid ~= nil end
function UnitGUID() return world.secretGuid and { secret = true } or world.targetGuid end
function issecretvalue(v) return type(v) == "table" and v.secret == true end
function InCombatLockdown() return world.combat end
C_QuestLog = {
    GetNumQuestLogEntries = function() return #world.quests end,
    GetInfo = function(i) return world.quests[i] end,
}
DEFAULT_CHAT_FRAME = { AddMessage = function(_, m) chat[#chat + 1] = m end }
SlashCmdList = {}

assert(loadfile(ADDON_DIR .. "Core.lua"))("WoWLorebook", ns)
check(eventFrame ~= nil, "event frame created")
eventFrame.scripts.OnEvent(eventFrame, "ADDON_LOADED", "WoWLorebook")
check(stripFrame ~= nil, "strip frame created")
eq(#stripFrame.textures, 29, "29 cell textures")
eq(WoWLorebookDB.cell, 2, "default cell size saved")

local frames = {}
local function captureFrame()
    local hex = {}
    for i = 1, 29 do
        local rgb = stripFrame.textures[i].rgb
        for c = 1, 3 do
            local v = math.floor(rgb[c] * 255 + 0.5)
            hex[#hex + 1] = string.format("%02x", v)
        end
    end
    return table.concat(hex)
end
local function cellByte(index0)
    local cell = stripFrame.textures[math.floor(index0 / 3) + 1].rgb
    return math.floor(cell[(index0 % 3) + 1] * 255 + 0.5)
end

-- Idle frame in Redridge.
frames[#frames + 1] = "idle " .. captureFrame()
eq(cellByte(3), 0x00, "idle action byte")
eq(cellByte(4) * 256 + cellByte(5), 1433, "rendered map id")

-- /lore loc
SlashCmdList.WOWLOREBOOK("loc")
frames[#frames + 1] = "loc " .. captureFrame()
eq(cellByte(3), 0x12, "loc: counter 1, mode 2")
eq(cellByte(24) * 65536 + cellByte(25) * 256 + cellByte(26), 20, "first quest skips header")
eq(cellByte(30) * 65536 + cellByte(31) * 256 + cellByte(32), 97279, "third quest")
eq(cellByte(33) * 65536 + cellByte(34) * 256 + cellByte(35), 0, "hidden quest skipped")

-- /lore npc with a secret GUID in combat.
world.secretGuid, world.combat = true, true
eventFrame.scripts.OnEvent(eventFrame, "PLAYER_TARGET_CHANGED")
SlashCmdList.WOWLOREBOOK("npc")
frames[#frames + 1] = "npc_secret " .. captureFrame()
eq(cellByte(16) * 16777216 + cellByte(17) * 65536 + cellByte(18) * 256 + cellByte(19), 0, "secret guid gives npc 0")
eq(cellByte(84) % 16, 2 + 4, "flags: combat + target hidden")

-- /lore npc out of combat.
world.secretGuid, world.combat = false, false
SlashCmdList.WOWLOREBOOK("npc")
frames[#frames + 1] = "npc " .. captureFrame()
eq(cellByte(19), 344 % 256, "npc id rendered")
eq(cellByte(3), 0x33, "npc: counter 3, mode 3")

-- Inside Blackfathom Deeps: no map position, instance flag set.
world.map, world.instanceType, world.instanceID, world.subzone = 221, "party", 48, "Moonshrine Ruins"
SlashCmdList.WOWLOREBOOK("inspect")
frames[#frames + 1] = "inspect_bfd " .. captureFrame()
eq(cellByte(6) * 256 + cellByte(7), 48, "instance id")
eq(cellByte(8) * 256 + cellByte(9), 0, "x is 0 in instance")
eq(cellByte(84) % 16, 1 + 8, "flags: instance + position unavailable")
eq(cellByte(20) * 256 + cellByte(21), P.unit16(0.25), "cursor x 25%")
eq(cellByte(22) * 256 + cellByte(23), P.unit16(0.25), "cursor y 25% from top")

-- Auto Location on a subzone change.
world.subzone = "The Pool of Ask'ar"
eventFrame.scripts.OnEvent(eventFrame, "ZONE_CHANGED")
eq(cellByte(3), 0x52, "auto location trigger: counter 5, mode 2")
frames[#frames + 1] = "auto_loc " .. captureFrame()

-- Settings commands.
SlashCmdList.WOWLOREBOOK("cell 3")
eq(WoWLorebookDB.cell, 3, "cell command")
SlashCmdList.WOWLOREBOOK("corner bottomright")
eq(WoWLorebookDB.corner, "BOTTOMRIGHT", "corner command")
SlashCmdList.WOWLOREBOOK("status")
check(chat[#chat]:find("instance 48", 1, true) ~= nil, "status output")

-- Every rendered frame must carry a valid CRC.
for _, line in ipairs(frames) do
    local hex = line:match(" (%x+)$")
    local bytes = {}
    for i = 1, #hex, 2 do bytes[#bytes + 1] = tonumber(hex:sub(i, i + 1), 16) end
    eq(bytes[86] * 256 + bytes[87], P.crc16(bytes, 85), "crc valid for " .. line:match("^(%S+)"))
end

if outPath then
    local f = assert(io.open(outPath, "w"))
    f:write(table.concat(frames, "\n"), "\n")
    f:close()
end

print(string.format("%d passed, %d failed", passes, failures))
os.exit(failures == 0 and 0 or 1)
