-- WoW Lorebook: pixel-strip protocol encoder (v1).
-- Pure Lua 5.1 with no WoW API calls, so it runs in the game and in the offline tests.
-- The byte layout is documented in docs/spec/protocol.md and mirrored by companion/lorebook/protocol.py.

local _, ns = ...
ns = ns or {}

local P = {}
ns.Protocol = P

P.VERSION = 1
P.FRAME_BYTES = 87
P.CELL_COUNT = 29 -- 87 bytes / 3 channels
P.MAX_QUESTS = 20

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
--   quests (array of quest IDs), flags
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
    b[85] = P.VERSION * 16 + clampInt(state.flags, 15)
    putUint(b, 85, P.crc16(b, 85), 2)
    return b
end

-- Groups bytes into RGB triples, each component 0..255.
function P.toCells(bytes)
    local cells = {}
    for i = 1, P.CELL_COUNT do
        local j = (i - 1) * 3
        cells[i] = { bytes[j + 1], bytes[j + 2], bytes[j + 3] }
    end
    return cells
end

return P
