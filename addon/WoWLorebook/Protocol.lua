-- WoW Lorebook: frame encoder (layout v2) and signal colours (format 2).
-- Pure Lua 5.1 with no WoW API calls, so it runs in the game and in the offline tests.
-- The byte layout is documented in docs/spec/protocol.md and mirrored by companion/lorebook/protocol.py.

local _, ns = ...
ns = ns or {}

local P = {}
ns.Protocol = P

P.VERSION = 2
P.FRAME_BYTES = 87
P.MAX_QUESTS = 19
P.HOVER_OFFSET = 81 -- 3 bytes: low 24 bits of the CRC-32 of the hovered name

P.MODE_IDLE = 0
P.MODE_INSPECT = 1
P.MODE_LOCATION = 2
P.MODE_NPC = 3

P.FLAG_IN_INSTANCE = 1
P.FLAG_IN_COMBAT = 2
P.FLAG_TARGET_HIDDEN = 4
P.FLAG_POSITION_UNAVAILABLE = 8

local floor = math.floor

-- Bit operations: use WoW's `bit` library when present, otherwise exact arithmetic
-- fallbacks (values stay below 2^32, which doubles represent exactly).
local band, bxor, rshift, lshift
if type(bit) == "table" and bit.bxor then
    -- WoW's bit library returns signed 32-bit results; normalise to unsigned.
    local function u(x) if x < 0 then return x + 4294967296 end return x end
    band = function(a, b) return u(bit.band(a, b)) end
    bxor = function(a, b) return u(bit.bxor(a, b)) end
    rshift = function(a, n) return u(bit.rshift(a, n)) end
    lshift = function(a, n) return u(bit.lshift(a, n)) end
else
    local function bitop(a, b, op)
        local result, place = 0, 1
        while a > 0 or b > 0 do
            local ra, rb = a % 2, b % 2
            if op(ra, rb) then result = result + place end
            a, b, place = (a - ra) / 2, (b - rb) / 2, place * 2
        end
        return result
    end
    band = function(a, b) return bitop(a, b, function(x, y) return x == 1 and y == 1 end) end
    bxor = function(a, b) return bitop(a, b, function(x, y) return x ~= y end) end
    rshift = function(a, n) return floor(a / 2 ^ n) end
    lshift = function(a, n) return (a * 2 ^ n) % 4294967296 end
end
P.band, P.bxor, P.rshift, P.lshift = band, bxor, rshift, lshift

-- CRC-32 (IEEE 802.3, reflected, poly 0xEDB88320), table-driven.
local crc32Table
local function buildCrc32Table()
    crc32Table = {}
    for i = 0, 255 do
        local c = i
        for _ = 1, 8 do
            if c % 2 == 1 then
                c = bxor(rshift(c, 1), 0xEDB88320)
            else
                c = rshift(c, 1)
            end
        end
        crc32Table[i] = c
    end
end

-- The hovered-name hash the frame carries: the low 24 bits of the CRC-32 (0 for no name).
function P.hoverHash(name)
    if type(name) ~= "string" or name == "" then return 0 end
    return P.crc32(name) % 16777216
end

function P.crc32(s)
    if not crc32Table then buildCrc32Table() end
    local crc = 0xFFFFFFFF
    for i = 1, #s do
        local byte = s:byte(i)
        crc = bxor(rshift(crc, 8), crc32Table[band(bxor(crc, byte), 0xFF)])
    end
    return bxor(crc, 0xFFFFFFFF)
end

-- CRC-16/CCITT-FALSE (poly 0x1021, init 0xFFFF, no reflection, no xorout).
function P.crc16(bytes, count)
    local crc = 0xFFFF
    for i = 1, count do
        crc = bxor(crc, lshift(bytes[i], 8) % 65536)
        for _ = 1, 8 do
            if crc >= 0x8000 then
                crc = bxor((crc * 2) % 65536, 0x1021)
            else
                crc = (crc * 2) % 65536
            end
        end
    end
    return crc
end

local function clampInt(v, maxValue)
    v = tonumber(v) or 0
    if v ~= v then return 0 end -- NaN
    v = floor(v + 0.5)
    if v < 0 then return 0 end
    if v > maxValue then return maxValue end
    return v
end

-- Normalised float (0..1) to uint16.
function P.unit16(f)
    f = tonumber(f)
    if not f or f ~= f then return 0 end
    if f < 0 then f = 0 elseif f > 1 then f = 1 end
    return floor(f * 65535 + 0.5)
end

local function putUint(bytes, offset, value, width)
    -- offset is 0-based like the spec; Lua tables are 1-based.
    for i = width - 1, 0, -1 do
        bytes[offset + i + 1] = value % 256
        value = floor(value / 256)
    end
end

function P.encodeAction(counter, mode)
    return (clampInt(counter, 4294967295) % 16) * 16 + clampInt(mode, 15)
end

-- Extracts the NPC ID from a creature/vehicle GUID string, e.g.
-- "Creature-0-1465-0-2105-448-000043F59F" -> 448. Returns 0 for players, pets, objects, nil.
function P.parseNpcId(guid)
    if type(guid) ~= "string" then return 0 end
    local unitType, npcId = guid:match("^(%a+)%-%d+%-%d+%-%d+%-%d+%-(%d+)%-")
    if unitType == "Creature" or unitType == "Vehicle" then
        return clampInt(npcId, 4294967295)
    end
    return 0
end

-- state fields (all optional):
--   counter, mode, uiMapID, instanceID, playerX, playerY (0..1 floats or nil),
--   subzoneHash, npcId, cursorX, cursorY (0..1, y measured from the top),
--   quests (array of quest IDs), hoverHash (24-bit), flags
-- Returns an array of P.FRAME_BYTES integers (1-based).
function P.packFrame(state)
    local b = {}
    for i = 1, P.FRAME_BYTES do b[i] = 0 end
    b[1], b[2], b[3] = 0xAA, 0x55, 0xFF
    b[4] = P.encodeAction(state.counter, state.mode)
    putUint(b, 4, clampInt(state.uiMapID, 65535), 2)
    putUint(b, 6, clampInt(state.instanceID, 65535), 2)
    putUint(b, 8, P.unit16(state.playerX), 2)
    putUint(b, 10, P.unit16(state.playerY), 2)
    putUint(b, 12, clampInt(state.subzoneHash, 4294967295), 4)
    putUint(b, 16, clampInt(state.npcId, 4294967295), 4)
    putUint(b, 20, P.unit16(state.cursorX), 2)
    putUint(b, 22, P.unit16(state.cursorY), 2)
    local quests = state.quests or {}
    for i = 1, P.MAX_QUESTS do
        putUint(b, 24 + (i - 1) * 3, clampInt(quests[i], 16777215), 3)
    end
    putUint(b, P.HOVER_OFFSET, clampInt(state.hoverHash, 16777215), 3)
    b[85] = P.VERSION * 16 + clampInt(state.flags, 15)
    putUint(b, 85, P.crc16(b, 85), 2)
    return b
end

------------------------------------------------------------------------
-- Signal format 2 (mirrors companion/lorebook/signal.py): a 7-cell plaque, then each byte as
-- four 2-bit symbols, one per colour channel, drawn at one of four levels. The plaque's
-- primaries mark the layout and its greys let the reader cancel the game's gamma, brightness
-- and contrast.
------------------------------------------------------------------------
P.LEVELS = { 0, 85, 170, 255 }
P.PLAQUE_CELLS = 7
P.DATA_CELLS = 116 -- 87 bytes * 4 symbols / 3 channels
P.SIGNAL_CELLS = 123
P.MARKS = {
    strip = { { 255, 0, 0 }, { 0, 255, 0 }, { 0, 0, 255 } },
    compass = { { 255, 0, 0 }, { 0, 0, 255 }, { 0, 255, 0 } },
}

-- Bytes to 2-bit symbols, most significant pair first (348 for a frame).
function P.toSymbols(bytes)
    local s = {}
    for i = 1, #bytes do
        local b = bytes[i]
        s[#s + 1] = floor(b / 64) % 4
        s[#s + 1] = floor(b / 16) % 4
        s[#s + 1] = floor(b / 4) % 4
        s[#s + 1] = b % 4
    end
    return s
end

-- The 123 cell colours (each {r, g, b}, 0..255), plaque first, for "strip" or "compass".
function P.signalColours(bytes, layout)
    local cells = {}
    for _, c in ipairs(P.MARKS[layout] or P.MARKS.strip) do cells[#cells + 1] = c end
    for _, v in ipairs(P.LEVELS) do cells[#cells + 1] = { v, v, v } end
    local s = P.toSymbols(bytes)
    for i = 1, #s, 3 do
        cells[#cells + 1] = { P.LEVELS[s[i] + 1], P.LEVELS[s[i + 1] + 1], P.LEVELS[s[i + 2] + 1] }
    end
    return cells
end

return P
