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
eq(P.MAX_QUESTS, 19, "19 quest slots in v2")
eq(frame[28] * 65536 + frame[29] * 256 + frame[30], 97279, "quest 2 (>65535)")
eq(frame[85], 0x22, "version 2 + flags")
eq(P.hoverHash("Kingsblood"), P.crc32("Kingsblood") % 16777216, "hover hash is the low 24 bits of the crc32")
eq(P.hoverHash(""), 0, "no name, no hover hash")
local hframe = P.packFrame({ hoverHash = 0xABCDEF, quests = { 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20 } })
eq(hframe[82] * 65536 + hframe[83] * 256 + hframe[84], 0xABCDEF, "hover hash at offset 81")
eq(hframe[79] * 65536 + hframe[80] * 256 + hframe[81], 19, "19th quest is the last slot")
eq(frame[86] * 256 + frame[87], P.crc16(frame, 85), "trailing crc16")
local sym = P.toSymbols({ 0x1B, 0xE4 })
eq(table.concat(sym, ","), "0,1,2,3,3,2,1,0", "symbols, most significant pair first")
local colours = P.signalColours(frame, "compass")
eq(#colours, 123, "123 signal cells")
eq(colours[2][3], 255, "compass plaque: blue second")
eq(colours[3][2], 255, "compass plaque: green third")
eq(P.signalColours(frame, "strip")[2][2], 255, "strip plaque: green second")
eq(colours[5][1], 85, "calibration grey 85")
-- First data cell holds the first three symbols of 0xAA: 2, 2, 2.
eq(colours[8][1] .. "," .. colours[8][2] .. "," .. colours[8][3], "170,170,170", "first data cell")

local Lns = {}
assert(loadfile(ADDON_DIR .. "Layout.lua"))("WoWLorebook", Lns)
for _, cell in ipairs({ 2, 3, 4 }) do
    eq(#Lns.Layout.compass[cell].cells, 123, "compass layout " .. cell .. " has 123 cells")
end

------------------------------------------------------------------------
-- Mocked WoW environment for Core.lua
------------------------------------------------------------------------
local textures = {}
local eventFrame, stripFrame
local named = {}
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
    if name then named[name] = f end
    if name == "WoWLorebookSignal" then stripFrame = f elseif not name then eventFrame = eventFrame or f end
    return f
end

UIParent = { GetEffectiveScale = function() return 0.8 end }
local now = 100
function GetTime() return now end
function GetPlayerFacing() return 1.25 end
function GetCVar(name) return ({ Gamma = "1.2", Brightness = "50", Contrast = "55" })[name] end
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
function UnitExists(u)
    if u == "mouseover" then return world.hoverGuid ~= nil end
    return world.targetGuid ~= nil
end
function UnitGUID(u)
    if u == "mouseover" then return world.hoverGuid end
    return world.secretGuid and { secret = true } or world.targetGuid
end
function UnitName(u) return u == "mouseover" and world.hoverName or nil end
function UnitIsPlayer() return false end
WorldFrame = { world = true }
local focus = WorldFrame
function GetMouseFocus() return focus end
local tipShown, tipText = false, nil
GameTooltip = {
    IsShown = function() return tipShown end,
    GetOwner = function() return UIParent end,
    SetOwner = function() end, SetText = function() end, AddLine = function() end, Show = function() end,
    Hide = function() end,
}
GameTooltipTextLeft1 = { GetText = function() return tipText end }
function issecretvalue(v) return type(v) == "table" and v.secret == true end
function InCombatLockdown() return world.combat end
C_QuestLog = {
    GetNumQuestLogEntries = function() return #world.quests end,
    GetInfo = function(i) return world.quests[i] end,
}
DEFAULT_CHAT_FRAME = { AddMessage = function(_, m) chat[#chat + 1] = m end }
SlashCmdList = {}

assert(loadfile(ADDON_DIR .. "Layout.lua"))("WoWLorebook", ns)
assert(loadfile(ADDON_DIR .. "Core.lua"))("WoWLorebook", ns)
check(eventFrame ~= nil, "event frame created")
eventFrame.scripts.OnEvent(eventFrame, "ADDON_LOADED", "WoWLorebook")
check(stripFrame ~= nil, "strip frame created")
check(#stripFrame.textures >= 123, "123 cell textures")
eq(WoWLorebookDB.cell, 2, "default cell size saved")
eq(WoWLorebookDB.style, "compass", "compass by default")

local frames = {}
local function captureFrame()
    local hex = {}
    for i = 1, 123 do
        local rgb = stripFrame.textures[i].rgb
        for c = 1, 3 do
            local v = math.floor(rgb[c] * 255 + 0.5)
            hex[#hex + 1] = string.format("%02x", v)
        end
    end
    return WoWLorebookDB.style .. ":" .. table.concat(hex)
end
-- Reads the drawn colours back into frame bytes (levels 0/85/170/255 -> symbols 0-3).
local function drawnBytes()
    local s = {}
    for i = 8, 123 do
        local rgb = stripFrame.textures[i].rgb
        for c = 1, 3 do s[#s + 1] = math.floor(rgb[c] * 255 / 85 + 0.5) end
    end
    local bytes = {}
    for i = 1, #s, 4 do bytes[#bytes + 1] = s[i] * 64 + s[i + 1] * 16 + s[i + 2] * 4 + s[i + 3] end
    return bytes
end
local function cellByte(index0)
    return drawnBytes()[index0 + 1]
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

-- Inspect with a creature under the cursor sends its NPC ID and name hash; with a world object, the
-- tooltip's name; then nothing hovered sends the target and no hash.
world.hoverGuid, world.hoverName = "Creature-0-1465-0-2105-682-000043F59F", "Stranglethorn Tiger"
WoWLorebook_Inspect()
eq(cellByte(16) * 16777216 + cellByte(17) * 65536 + cellByte(18) * 256 + cellByte(19), 682, "inspect: hovered npc")
eq(cellByte(81) * 65536 + cellByte(82) * 256 + cellByte(83), P.hoverHash("Stranglethorn Tiger"), "inspect: hovered name")
frames[#frames + 1] = "inspect_hover " .. captureFrame()
world.hoverGuid, world.hoverName = nil, nil
tipShown, tipText = true, "Kingsblood"
WoWLorebook_Inspect()
eq(cellByte(19), 344 % 256, "inspect: no creature hovered, the target is sent")
eq(cellByte(81) * 65536 + cellByte(82) * 256 + cellByte(83), P.hoverHash("Kingsblood"), "inspect: tooltip name")
tipShown, tipText = false, nil
WoWLorebook_Location()
eq(cellByte(81) * 65536 + cellByte(82) * 256 + cellByte(83), 0, "location: no hover hash")

-- The buttons: Location fires at once; Inspect arms and fires when the cursor rests on the world.
check(named.WoWLorebookButtons ~= nil, "button bar created")
local counter = cellByte(3)
named.WoWLorebookButton_loc.scripts.OnClick(named.WoWLorebookButton_loc, "LeftButton")
eq(cellByte(3) % 16, 2, "location button triggers Location")
check(cellByte(3) ~= counter, "location button counts a trigger")
local inspectButton = named.WoWLorebookButton_inspect
inspectButton.scripts.OnClick(inspectButton, "LeftButton")
check(chat[#chat]:find("Point at", 1, true) ~= nil, "inspect button arms")
counter = cellByte(3)
eventFrame.scripts.OnUpdate(eventFrame, 0.01)
now = now + 0.5
eventFrame.scripts.OnUpdate(eventFrame, 0.01)
eq(cellByte(3), counter, "armed: nothing yet")
now = now + 0.6
eventFrame.scripts.OnUpdate(eventFrame, 0.01)
eq(cellByte(3) % 16, 1, "armed: the cursor rested on the world, Inspect fires")
-- Armed, then a tooltip appears: it fires at once.
inspectButton.scripts.OnClick(inspectButton, "LeftButton")
focus = {} -- over some other frame
tipShown, tipText = true, "Giant Clam"
eventFrame.scripts.OnUpdate(eventFrame, 0.01)
eq(cellByte(81) * 65536 + cellByte(82) * 256 + cellByte(83), P.hoverHash("Giant Clam"), "armed: fires on a tooltip")
tipShown, tipText, focus = false, nil, WorldFrame
-- Armed and nothing pointed at: it gives up.
inspectButton.scripts.OnClick(inspectButton, "LeftButton")
focus = {}
now = now + 9
eventFrame.scripts.OnUpdate(eventFrame, 0.01)
check(chat[#chat]:find("cancelled", 1, true) ~= nil, "armed inspect times out")
focus = WorldFrame
SlashCmdList.WOWLOREBOOK("buttons")
eq(WoWLorebookDB.buttons, false, "buttons command hides them")
SlashCmdList.WOWLOREBOOK("buttons")

-- Auto Location on a subzone change.
world.subzone = "The Pool of Ask'ar"
eventFrame.scripts.OnEvent(eventFrame, "ZONE_CHANGED")
eq(cellByte(3) % 16, 2, "auto location trigger: mode 2")
frames[#frames + 1] = "auto_loc " .. captureFrame()

-- Events mode: moving around redraws nothing until an event or the heartbeat.
local before = captureFrame()
world.combat = true
eventFrame.scripts.OnUpdate(eventFrame, 0.6)
eq(captureFrame(), before, "no redraw between events")
now = now + 31
eventFrame.scripts.OnUpdate(eventFrame, 0.6)
check(captureFrame() ~= before, "heartbeat redraws")
SlashCmdList.WOWLOREBOOK("live")
eq(WoWLorebookDB.live, true, "live command")
before = captureFrame()
world.combat = false
eventFrame.scripts.OnUpdate(eventFrame, 0.6)
check(captureFrame() ~= before, "live mode redraws on movement")
SlashCmdList.WOWLOREBOOK("live")

-- The strip style.
SlashCmdList.WOWLOREBOOK("style strip")
eq(WoWLorebookDB.style, "strip", "style command")
frames[#frames + 1] = "strip " .. captureFrame()
eq(stripFrame.textures[2].rgb[2], 1, "strip plaque: green second")
SlashCmdList.WOWLOREBOOK("style compass")
SlashCmdList.WOWLOREBOOK("cell 1")
eq(WoWLorebookDB.cell, 2, "compass refuses 1 px cells")
SlashCmdList.WOWLOREBOOK("move")
check(chat[#chat]:find("drag", 1, true) ~= nil, "move unlocks")
SlashCmdList.WOWLOREBOOK("move")

-- Settings commands.
SlashCmdList.WOWLOREBOOK("cell 3")
eq(WoWLorebookDB.cell, 3, "cell command")
SlashCmdList.WOWLOREBOOK("corner bottomright")
eq(WoWLorebookDB.corner, "BOTTOMRIGHT", "corner command")
SlashCmdList.WOWLOREBOOK("status")
check(chat[#chat - 1]:find("instance 48", 1, true) ~= nil, "status output")
check(chat[#chat]:find("gamma 1.2", 1, true) ~= nil, "status shows video settings")

-- Every rendered frame must carry a valid CRC.
for _, line in ipairs(frames) do
    local hex = line:match(":(%x+)$")
    local s = {}
    for i = 7 * 6 + 1, #hex, 2 do s[#s + 1] = math.floor(tonumber(hex:sub(i, i + 1), 16) / 85 + 0.5) end
    local bytes = {}
    for i = 1, #s, 4 do bytes[#bytes + 1] = s[i] * 64 + s[i + 1] * 16 + s[i + 2] * 4 + s[i + 3] end
    eq(bytes[86] * 256 + bytes[87], P.crc16(bytes, 85), "crc valid for " .. line:match("^(%S+)"))
end

if outPath then
    local f = assert(io.open(outPath, "w"))
    f:write(table.concat(frames, "\n"), "\n")
    f:close()
end

print(string.format("%d passed, %d failed", passes, failures))
os.exit(failures == 0 and 0 or 1)
