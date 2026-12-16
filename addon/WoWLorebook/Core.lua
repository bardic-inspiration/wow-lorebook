-- WoW Lorebook: read-only state broadcaster.
-- Draws a row of solid-colour cells in a screen corner that encode game state (see Protocol.lua).
-- It reads public game state only, sends no input and talks to no other program.

local ADDON_NAME, ns = ...
local P = ns.Protocol

local DEFAULTS = {
    enabled = true,
    corner = "TOPLEFT", -- TOPLEFT, TOPRIGHT, BOTTOMLEFT, BOTTOMRIGHT
    cell = 2,           -- physical pixels per cell edge (1-4)
    autoLocation = true,
}

local state = {
    counter = 0,
    mode = P.MODE_IDLE,
    quests = {},
}
local lastSubzoneText, lastSubzoneHash = nil, 0
local db
local strip, cells = nil, {}
local MOVEMENT_INTERVAL = 0.5 -- ~2 Hz

------------------------------------------------------------------------
-- Safe API helpers. Forever marks some values secret (for example UnitGUID
-- when unit identity is restricted); a secret value must not be compared or parsed.
------------------------------------------------------------------------
local function isSecret(v)
    if v == nil then return false end
    if issecretvalue and issecretvalue(v) then return true end
    if canaccessvalue and not canaccessvalue(v) then return true end
    return false
end

local function readable(v)
    if isSecret(v) then return nil end
    return v
end

local function getMapAndPosition()
    local mapID, x, y, posMissing = 0, nil, nil, true
    if C_Map and C_Map.GetBestMapForUnit then
        mapID = readable(C_Map.GetBestMapForUnit("player")) or 0
        if mapID ~= 0 and C_Map.GetPlayerMapPosition then
            local pos = C_Map.GetPlayerMapPosition(mapID, "player")
            if pos and not isSecret(pos) then
                local px, py
                if pos.GetXY then px, py = pos:GetXY() else px, py = pos.x, pos.y end
                px, py = readable(px), readable(py)
                if px and py then x, y, posMissing = px, py, false end
            end
        end
    end
    return mapID, x, y, posMissing
end

local function getInstanceID()
    if not GetInstanceInfo then return 0, false end
    local _, instanceType, _, _, _, _, _, instanceID = GetInstanceInfo()
    instanceType, instanceID = readable(instanceType), readable(instanceID)
    if instanceType and instanceType ~= "none" and instanceID then
        return instanceID, true
    end
    return 0, false
end

local function getSubzoneHash()
    local text = readable(GetSubZoneText and GetSubZoneText()) or ""
    if text ~= lastSubzoneText then
        lastSubzoneText = text
        lastSubzoneHash = (text == "") and 0 or P.crc32(text)
    end
    return lastSubzoneHash
end

local function getTargetNpcId()
    if not UnitExists or not UnitExists("target") then return 0, false end
    local guid = UnitGUID("target")
    if isSecret(guid) then return 0, true end
    return P.parseNpcId(guid), false
end

-- Cursor position normalised to 0..1, with Y measured from the top of the screen.
local function getCursor()
    if not GetCursorPosition then return 0, 0 end
    local cx, cy = GetCursorPosition()
    local scale = UIParent:GetEffectiveScale()
    local w, h = GetScreenWidth() * scale, GetScreenHeight() * scale
    if not cx or w <= 0 or h <= 0 then return 0, 0 end
    return cx / w, 1 - (cy / h)
end

local function collectQuests()
    local quests = {}
    if C_QuestLog and C_QuestLog.GetNumQuestLogEntries and C_QuestLog.GetInfo then
        -- Forever and modern clients.
        local numEntries = C_QuestLog.GetNumQuestLogEntries() or 0
        for i = 1, numEntries do
            local info = C_QuestLog.GetInfo(i)
            if info and not info.isHeader and not info.isHidden then
                local id = readable(info.questID)
                if id and id > 0 then quests[#quests + 1] = id end
                if #quests >= P.MAX_QUESTS then break end
            end
        end
    elseif GetNumQuestLogEntries and GetQuestLogTitle then
        -- Classic Era legacy API.
        local numEntries = GetNumQuestLogEntries() or 0
        for i = 1, numEntries do
            local _, _, _, isHeader, _, _, _, questID = GetQuestLogTitle(i)
            if not isHeader and questID and questID > 0 then quests[#quests + 1] = questID end
            if #quests >= P.MAX_QUESTS then break end
        end
    end
    state.quests = quests
end

------------------------------------------------------------------------
-- Strip rendering
------------------------------------------------------------------------
local function physicalPixel()
    -- Size of one physical screen pixel in the units of an unparented frame at scale 1.
    local _, physH = GetPhysicalScreenSize()
    if not physH or physH <= 0 then return 1 end
    return 768 / physH
end

local function layoutStrip()
    if not strip then return end
    local px = physicalPixel()
    local size = math.max(1, math.min(4, math.floor(db.cell or 2))) * px
    strip:ClearAllPoints()
    strip:SetPoint(db.corner) -- unparented, so this anchors to the screen corner
    strip:SetSize(size * P.CELL_COUNT, size)
    for i = 1, P.CELL_COUNT do
        local t = cells[i]
        t:ClearAllPoints()
        t:SetSize(size, size)
        -- Cells always run left-to-right so the reader scans one direction.
        t:SetPoint("TOPLEFT", strip, "TOPLEFT", (i - 1) * size, 0)
    end
    strip:SetShown(db.enabled)
end

local function createStrip()
    -- No parent: stays visible when the UI is hidden with Alt+Z and ignores UI scale.
    strip = CreateFrame("Frame", "WoWLorebookStrip", nil)
    strip:SetFrameStrata("TOOLTIP")
    strip:SetFrameLevel(9999)
    strip:SetScale(1)
    for i = 1, P.CELL_COUNT do
        local t = strip:CreateTexture(nil, "OVERLAY")
        if t.SetSnapToPixelGrid then t:SetSnapToPixelGrid(false) end
        if t.SetTexelSnappingBias then t:SetTexelSnappingBias(0) end
        t:SetColorTexture(0, 0, 0, 1)
        cells[i] = t
    end
    layoutStrip()
end

local function render()
    if not strip or not db.enabled then return end
    local bytes = P.packFrame(state)
    local rgb = P.toCells(bytes)
    for i = 1, P.CELL_COUNT do
        local c = rgb[i]
        cells[i]:SetColorTexture(c[1] / 255, c[2] / 255, c[3] / 255, 1)
    end
end

local function refresh(full)
    local mapID, x, y, posMissing = getMapAndPosition()
    local instanceID, inInstance = getInstanceID()
    local npcId, hidden = getTargetNpcId()
    state.uiMapID = mapID
    state.instanceID = instanceID
    state.playerX, state.playerY = x, y
    state.subzoneHash = getSubzoneHash()
    state.npcId = npcId
    state.cursorX, state.cursorY = getCursor()
    if full then collectQuests() end
    local flags = 0
    if inInstance then flags = flags + P.FLAG_IN_INSTANCE end
    if InCombatLockdown and InCombatLockdown() then flags = flags + P.FLAG_IN_COMBAT end
    if hidden then flags = flags + P.FLAG_TARGET_HIDDEN end
    if posMissing then flags = flags + P.FLAG_POSITION_UNAVAILABLE end
    state.flags = flags
    render()
end

local function trigger(mode)
    state.counter = (state.counter + 1) % 16
    state.mode = mode
    refresh(true)
end

------------------------------------------------------------------------
-- Events
------------------------------------------------------------------------
local frame = CreateFrame("Frame")
local elapsedSince = 0
local lastAutoSubzone

frame:SetScript("OnUpdate", function(_, elapsed)
    elapsedSince = elapsedSince + elapsed
    if elapsedSince >= MOVEMENT_INTERVAL then
        elapsedSince = 0
        refresh(false)
    end
end)

frame:SetScript("OnEvent", function(_, event, arg1)
    if event == "ADDON_LOADED" and arg1 == ADDON_NAME then
        WoWLorebookDB = WoWLorebookDB or {}
        db = WoWLorebookDB
        for k, v in pairs(DEFAULTS) do
            if db[k] == nil then db[k] = v end
        end
        createStrip()
        refresh(true)
    elseif not db then
        return
    elseif event == "ZONE_CHANGED" or event == "ZONE_CHANGED_INDOORS" or event == "ZONE_CHANGED_NEW_AREA" then
        refresh(true)
        -- Auto Location mode: a subzone change counts as a Location trigger.
        if db.autoLocation and lastSubzoneText ~= "" and lastSubzoneText ~= lastAutoSubzone then
            lastAutoSubzone = lastSubzoneText
            trigger(P.MODE_LOCATION)
        end
    elseif event == "DISPLAY_SIZE_CHANGED" or event == "UI_SCALE_CHANGED" then
        layoutStrip()
        refresh(false)
    else
        refresh(true)
    end
end)

for _, e in ipairs({ "ADDON_LOADED", "PLAYER_ENTERING_WORLD", "ZONE_CHANGED", "ZONE_CHANGED_INDOORS",
    "ZONE_CHANGED_NEW_AREA", "QUEST_LOG_UPDATE", "PLAYER_TARGET_CHANGED", "PLAYER_REGEN_DISABLED",
    "PLAYER_REGEN_ENABLED", "DISPLAY_SIZE_CHANGED", "UI_SCALE_CHANGED" }) do
    pcall(frame.RegisterEvent, frame, e)
end

------------------------------------------------------------------------
-- Slash commands
------------------------------------------------------------------------
local function say(msg)
    DEFAULT_CHAT_FRAME:AddMessage("|cffd4af37Lorebook:|r " .. msg)
end

SLASH_WOWLOREBOOK1 = "/lore"
SlashCmdList.WOWLOREBOOK = function(input)
    local cmd, rest = (input or ""):lower():match("^%s*(%S*)%s*(.-)%s*$")
    if cmd == "inspect" then
        trigger(P.MODE_INSPECT)
    elseif cmd == "loc" or cmd == "location" then
        trigger(P.MODE_LOCATION)
    elseif cmd == "npc" then
        if state.npcId == 0 then say("Target an NPC first.") end
        trigger(P.MODE_NPC)
    elseif cmd == "show" or cmd == "hide" then
        db.enabled = (cmd == "show")
        layoutStrip()
        refresh(true)
        say("strip " .. (db.enabled and "shown" or "hidden"))
    elseif cmd == "corner" then
        local c = rest:upper()
        if c == "TOPLEFT" or c == "TOPRIGHT" or c == "BOTTOMLEFT" or c == "BOTTOMRIGHT" then
            db.corner = c
            layoutStrip()
            refresh(false)
            say("corner " .. c)
        else
            say("usage: /lore corner topleft|topright|bottomleft|bottomright")
        end
    elseif cmd == "cell" then
        local n = tonumber(rest)
        if n and n >= 1 and n <= 4 then
            db.cell = math.floor(n)
            layoutStrip()
            refresh(false)
            say("cell size " .. db.cell .. " px")
        else
            say("usage: /lore cell 1-4")
        end
    elseif cmd == "auto" then
        db.autoLocation = not db.autoLocation
        say("auto Location on subzone change " .. (db.autoLocation and "on" or "off"))
    elseif cmd == "status" then
        say(("map %d instance %d subzone %q npc %d quests %d counter %d mode %d flags %d"):format(
            state.uiMapID or 0, state.instanceID or 0, lastSubzoneText or "", state.npcId or 0,
            #state.quests, state.counter, state.mode, state.flags or 0))
    else
        say("/lore inspect | loc | npc | status | show | hide | corner <c> | cell <1-4> | auto")
    end
end

ns.Core = { refresh = refresh, trigger = trigger, state = state }
