-- WoW Lorebook: read-only state broadcaster.
-- Draws solid-colour cells that encode game state (see Protocol.lua): a compass, or a strip in a corner.
-- It reads public game state only, sends no input and talks to no other program.

local ADDON_NAME, ns = ...
local P = ns.Protocol

local DEFAULTS = {
    enabled = true,
    style = "compass",  -- compass (top centre, movable) or strip (a row of cells in a corner)
    corner = "TOPLEFT", -- strip only: TOPLEFT, TOPRIGHT, BOTTOMLEFT, BOTTOMRIGHT
    cell = 2,           -- physical pixels per cell edge (strip 1-4, compass 2-4)
    autoLocation = true,
    live = false,       -- redraw twice a second instead of on events and the heartbeat
    heartbeat = 30,     -- seconds between redraws with no event
    buttons = true,     -- the Location / NPC / Inspect buttons under the compass
}

local state = {
    counter = 0,
    mode = P.MODE_IDLE,
    quests = {},
    hoverHash = 0, -- what the cursor was on at the last Inspect (see getHover)
    hoverNpc = 0,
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

-- What the cursor is on: (npc ID, 24-bit name hash, found). A creature under the cursor gives its
-- NPC ID and name; a world object (a herb, a chest, a sign) gives the first line of the tooltip the
-- game shows for it, which is anchored to UIParent (a button's tooltip is anchored to the button).
-- Players give nothing.
local function getHover()
    if UnitExists and UnitExists("mouseover") then
        if UnitIsPlayer and UnitIsPlayer("mouseover") then return 0, 0, false end
        local guid, name = UnitGUID("mouseover"), UnitName and UnitName("mouseover")
        local npc = isSecret(guid) and 0 or P.parseNpcId(guid)
        return npc, P.hoverHash(readable(name)), true
    end
    local tip = GameTooltip
    if tip and tip.IsShown and tip:IsShown() and tip.GetOwner and tip:GetOwner() == UIParent then
        local line = _G and _G["GameTooltipTextLeft1"]
        local text = line and line.GetText and readable(line:GetText())
        if type(text) == "string" and text ~= "" then return 0, P.hoverHash(text), true end
    end
    return 0, 0, false
end

-- Is the cursor over the 3D world rather than over a frame?
local function cursorOnWorld()
    local focus
    if GetMouseFoci then
        local foci = GetMouseFoci()
        focus = foci and foci[1]
    elseif GetMouseFocus then
        focus = GetMouseFocus()
    end
    return focus == nil or focus == WorldFrame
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
-- Signal rendering: the straight strip in a corner, or the compass (signal.py has the layouts).
------------------------------------------------------------------------
local ART = "Interface\\AddOns\\" .. ADDON_NAME .. "\\Art\\"
local ART_CANVAS = { [2] = 128, [3] = 128, [4] = 256 } -- texture sizes of CompassFace2/3/4
local face, needle, moverGlow
local lastRender = 0
local moving = false

local function physicalPixel()
    -- Size of one physical screen pixel in the units of an unparented frame at scale 1.
    local _, physH = GetPhysicalScreenSize()
    if not physH or physH <= 0 then return 1 end
    return 768 / physH
end

local function clampCell(n, lo)
    return math.max(lo, math.min(4, math.floor(tonumber(n) or 2)))
end

local function compassGeometry()
    local cell = clampCell(db.cell, 2)
    return cell, ns.Layout.compass[cell]
end

local function layoutStrip()
    if not strip then return end
    local px = physicalPixel()
    strip:ClearAllPoints()
    if db.style == "strip" then
        local cell = clampCell(db.cell, 1)
        strip:SetPoint(db.corner) -- unparented, so this anchors to the screen corner
        strip:SetSize(cell * px * P.SIGNAL_CELLS, cell * px)
        for i = 1, P.SIGNAL_CELLS do
            local t = cells[i]
            t:ClearAllPoints()
            t:SetSize(cell * px, cell * px)
            -- Cells always run left-to-right so the reader scans one direction.
            t:SetPoint("TOPLEFT", strip, "TOPLEFT", (i - 1) * cell * px, 0)
        end
        face:Hide()
        needle:Hide()
    else
        local cell, L = compassGeometry()
        local physW = GetPhysicalScreenSize()
        local x = db.compassX or math.floor(((physW or 1920) - L.w) / 2)
        local y = db.compassY or 4
        -- Whole physical pixels from the top-left, so every gem lands on the pixel grid.
        strip:SetPoint("TOPLEFT", nil, "TOPLEFT", x * px, -y * px)
        strip:SetSize(L.w * px, L.h * px)
        for i = 1, P.SIGNAL_CELLS do
            local t, pos = cells[i], L.cells[i]
            t:ClearAllPoints()
            t:SetSize(cell * px, cell * px)
            t:SetPoint("TOPLEFT", strip, "TOPLEFT", pos[1] * px, -pos[2] * px)
        end
        local canvas = ART_CANVAS[cell]
        face:SetTexture(ART .. "CompassFace" .. cell)
        face:SetTexCoord(0, L.w / canvas, 0, L.h / canvas)
        face:ClearAllPoints()
        face:SetPoint("TOPLEFT", strip, "TOPLEFT", 0, 0)
        face:SetSize(L.w * px, L.h * px)
        face:Show()
        local n = math.floor(L.face * 2) * px
        needle:ClearAllPoints()
        needle:SetPoint("CENTER", strip, "TOPLEFT", L.cx * px, -L.cy * px)
        needle:SetSize(n, n)
    end
    strip:SetShown(db.enabled)
end

local function createStrip()
    -- No parent: stays visible when the UI is hidden with Alt+Z and ignores UI scale.
    strip = CreateFrame("Frame", "WoWLorebookSignal", nil)
    strip:SetFrameStrata("TOOLTIP")
    strip:SetFrameLevel(9999)
    strip:SetScale(1)
    for i = 1, P.SIGNAL_CELLS do
        local t = strip:CreateTexture(nil, "OVERLAY")
        if t.SetSnapToPixelGrid then t:SetSnapToPixelGrid(false) end
        if t.SetTexelSnappingBias then t:SetTexelSnappingBias(0) end
        t:SetColorTexture(0, 0, 0, 1)
        cells[i] = t
    end
    face = strip:CreateTexture(nil, "BACKGROUND")
    needle = strip:CreateTexture(nil, "ARTWORK")
    needle:SetTexture(ART .. "CompassNeedle")
    needle:Hide()
    moverGlow = strip:CreateTexture(nil, "BORDER")
    moverGlow:SetAllPoints(strip)
    moverGlow:SetColorTexture(1, 0.82, 0, 0.35)
    moverGlow:Hide()
    strip:SetMovable(true)
    strip:SetClampedToScreen(true)
    strip:RegisterForDrag("LeftButton")
    strip:SetScript("OnDragStart", function(self) self:StartMoving() end)
    strip:SetScript("OnDragStop", function(self)
        self:StopMovingOrSizing()
        local px = physicalPixel()
        db.compassX = math.floor((self:GetLeft() or 0) / px + 0.5)
        db.compassY = math.floor((768 - (self:GetTop() or 768)) / px + 0.5)
        layoutStrip()
    end)
    strip:EnableMouse(false)
    layoutStrip()
end

local layoutAll -- layoutStrip plus the buttons, defined below

local function render()
    if not strip or not db.enabled then return end
    lastRender = GetTime and GetTime() or 0
    local colours = P.signalColours(P.packFrame(state), db.style == "strip" and "strip" or "compass")
    for i = 1, P.SIGNAL_CELLS do
        local c = colours[i]
        cells[i]:SetColorTexture(c[1] / 255, c[2] / 255, c[3] / 255, 1)
    end
end

-- Facing: the needle points where the character faces, north up (like the minimap arrow).
local lastFacing
local function updateNeedle()
    if not needle or db.style == "strip" or not db.enabled then return end
    local f = GetPlayerFacing and readable(GetPlayerFacing())
    if not f then
        if lastFacing then needle:Hide(); lastFacing = nil end
        return
    end
    if f ~= lastFacing then
        needle:SetRotation(f)
        needle:Show()
        lastFacing = f
    end
end

-- show: redraw the signal now. Otherwise it changes only on events (a trigger, a new subzone,
-- entering the world) and every db.heartbeat seconds, unless db.live is on.
local function refresh(full, show)
    local mapID, x, y, posMissing = getMapAndPosition()
    local instanceID, inInstance = getInstanceID()
    local npcId, hidden = getTargetNpcId()
    if state.mode == P.MODE_INSPECT and state.hoverNpc > 0 then
        -- Inspect sends the creature under the cursor; the target only when nothing was hovered.
        npcId, hidden = state.hoverNpc, false
    end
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
    if show or db.live then render() end
end

local disarm
local function trigger(mode)
    if disarm then disarm() end
    state.counter = (state.counter + 1) % 16
    state.mode = mode
    if mode == P.MODE_INSPECT then
        local npc, hash = getHover()
        state.hoverNpc, state.hoverHash = npc, hash
    else
        state.hoverNpc, state.hoverHash = 0, 0
    end
    refresh(true, true)
end

------------------------------------------------------------------------
-- Buttons under the compass. Location and NPC fire at once. Inspect needs the cursor on the
-- world, so its button arms it: the next creature or object the cursor rests on (or, failing a
-- tooltip, the spot where the cursor rests for a second) is inspected. The key bindings (Key
-- Bindings > AddOns > WoW Lorebook) inspect what is under the cursor straight away.
------------------------------------------------------------------------
local say -- defined with the slash commands
local bar, buttons = nil, {}
local armed -- { untilT, x, y, since }
local ARM_SECONDS, REST_SECONDS = 8, 1.0

local function armedLook(on)
    local b = buttons.inspect
    if b and b.glow then b.glow:SetShown(on) end
end

disarm = function()
    if armed then armed = nil; armedLook(false) end
end

local function armInspect()
    if armed then disarm(); say("Inspect cancelled."); return end
    armed = { untilT = (GetTime and GetTime() or 0) + ARM_SECONDS }
    armedLook(true)
    say("Point at something: a creature, a plant, an object or a spot.")
end

local function watchArmed()
    if not armed then return end
    local t = GetTime and GetTime() or 0
    if t > armed.untilT then
        disarm()
        say("Inspect cancelled: nothing pointed at.")
        return
    end
    local _, hash, found = getHover()
    if found and hash ~= 0 then trigger(P.MODE_INSPECT); return end
    if not cursorOnWorld() or not GetCursorPosition then armed.x = nil; return end
    local x, y = GetCursorPosition()
    if armed.x and math.abs(x - armed.x) < 4 and math.abs(y - armed.y) < 4 then
        if t - armed.since >= REST_SECONDS then trigger(P.MODE_INSPECT) end
    else
        armed.x, armed.y, armed.since = x, y, t
    end
end

local function npcCommand()
    if state.npcId == 0 then say("Target an NPC first.") end
    trigger(P.MODE_NPC)
end

local BUTTONS = {
    { key = "loc", icon = "Interface\\Icons\\INV_Misc_Map_01", title = "Lore of this place",
      run = function() trigger(P.MODE_LOCATION) end },
    { key = "npc", icon = "Interface\\GossipFrame\\GossipGossipIcon", title = "Lore of your target",
      run = function() npcCommand() end },
    { key = "inspect", icon = "Interface\\Icons\\INV_Misc_Spyglass_02", title = "Look closer",
      hint = "Click, then point at something in the world.", run = function() armInspect() end },
}
local BUTTON_SIZE, BUTTON_GAP = 22, 4

local function layoutButtons()
    if not bar then return end
    bar:ClearAllPoints()
    if db.style == "strip" then
        bar:SetPoint("TOP", UIParent, "TOP", 0, -6)
    else
        bar:SetPoint("TOP", strip, "BOTTOM", 0, -2)
    end
    bar:SetShown(db.enabled and db.buttons)
end

local function createButtons()
    bar = CreateFrame("Frame", "WoWLorebookButtons", UIParent)
    bar:SetSize(#BUTTONS * BUTTON_SIZE + (#BUTTONS - 1) * BUTTON_GAP, BUTTON_SIZE)
    bar:SetFrameStrata("MEDIUM")
    for i, spec in ipairs(BUTTONS) do
        local b = CreateFrame("Button", "WoWLorebookButton_" .. spec.key, bar)
        b:SetSize(BUTTON_SIZE, BUTTON_SIZE)
        b:SetPoint("LEFT", bar, "LEFT", (i - 1) * (BUTTON_SIZE + BUTTON_GAP), 0)
        local icon = b:CreateTexture(nil, "ARTWORK")
        icon:SetAllPoints(b)
        icon:SetTexture(spec.icon)
        icon:SetTexCoord(0.08, 0.92, 0.08, 0.92)
        b:SetHighlightTexture("Interface\\Buttons\\ButtonHilight-Square", "ADD")
        b:SetPushedTexture("Interface\\Buttons\\UI-Quickslot-Depress")
        local glow = b:CreateTexture(nil, "OVERLAY")
        glow:SetAllPoints(b)
        glow:SetTexture("Interface\\Buttons\\CheckButtonHilight")
        glow:SetBlendMode("ADD")
        glow:Hide()
        b.glow = glow
        b:RegisterForClicks("LeftButtonUp", "RightButtonUp")
        b:SetScript("OnClick", function(_, mouse)
            if mouse == "RightButton" then disarm(); return end
            spec.run()
        end)
        b:SetScript("OnEnter", function(self)
            if not GameTooltip then return end
            GameTooltip:SetOwner(self, "ANCHOR_BOTTOM")
            GameTooltip:SetText(spec.title)
            if spec.hint then GameTooltip:AddLine(spec.hint, 1, 1, 1, true) end
            GameTooltip:Show()
        end)
        b:SetScript("OnLeave", function() if GameTooltip then GameTooltip:Hide() end end)
        buttons[spec.key] = b
    end
    layoutButtons()
end

------------------------------------------------------------------------
-- Events
------------------------------------------------------------------------
local frame = CreateFrame("Frame")
local elapsedSince = 0
local lastAutoSubzone

frame:SetScript("OnUpdate", function(_, elapsed)
    if not db then return end
    updateNeedle()
    watchArmed()
    elapsedSince = elapsedSince + elapsed
    if elapsedSince >= MOVEMENT_INTERVAL then
        elapsedSince = 0
        local now = GetTime and GetTime() or 0
        refresh(false, now - lastRender >= (db.heartbeat or 30))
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
        createButtons()
        refresh(true, true)
    elseif not db then
        return
    elseif event == "ZONE_CHANGED" or event == "ZONE_CHANGED_INDOORS" or event == "ZONE_CHANGED_NEW_AREA" then
        refresh(true, true)
        -- Auto Location mode: a subzone change counts as a Location trigger.
        if db.autoLocation and lastSubzoneText ~= "" and lastSubzoneText ~= lastAutoSubzone then
            lastAutoSubzone = lastSubzoneText
            trigger(P.MODE_LOCATION)
        end
    elseif event == "DISPLAY_SIZE_CHANGED" or event == "UI_SCALE_CHANGED" then
        layoutAll()
        refresh(false, true)
    elseif event == "PLAYER_ENTERING_WORLD" then
        refresh(true, true)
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
say = function(msg)
    DEFAULT_CHAT_FRAME:AddMessage("|cffd4af37Lorebook:|r " .. msg)
end

layoutAll = function()
    layoutStrip()
    layoutButtons()
end

-- Key bindings (Bindings.xml): Key Bindings > AddOns > WoW Lorebook.
BINDING_HEADER_WOWLOREBOOK = "WoW Lorebook"
BINDING_NAME_WOWLOREBOOK_INSPECT = "Inspect what is under the cursor"
BINDING_NAME_WOWLOREBOOK_LOCATION = "Lore of this place"
BINDING_NAME_WOWLOREBOOK_NPC = "Lore of your target"
function WoWLorebook_Inspect() if db then trigger(P.MODE_INSPECT) end end
function WoWLorebook_Location() if db then trigger(P.MODE_LOCATION) end end
function WoWLorebook_Npc() if db then npcCommand() end end

SLASH_WOWLOREBOOK1 = "/lore"
SlashCmdList.WOWLOREBOOK = function(input)
    local cmd, rest = (input or ""):lower():match("^%s*(%S*)%s*(.-)%s*$")
    if cmd == "inspect" then
        trigger(P.MODE_INSPECT)
    elseif cmd == "loc" or cmd == "location" then
        trigger(P.MODE_LOCATION)
    elseif cmd == "npc" then
        npcCommand()
    elseif cmd == "show" or cmd == "hide" then
        db.enabled = (cmd == "show")
        layoutAll()
        refresh(true, true)
        say("signal " .. (db.enabled and "shown" or "hidden"))
    elseif cmd == "style" then
        if rest == "compass" or rest == "strip" then
            db.style = rest
            if rest == "compass" and (db.cell or 2) < 2 then db.cell = 2 end
            layoutAll()
            refresh(true, true)
            say("style " .. rest)
        else
            say("usage: /lore style compass|strip")
        end
    elseif cmd == "move" then
        if db.style == "strip" then
            say("the strip sits in a corner; use /lore corner, or /lore style compass")
        else
            moving = not moving
            strip:EnableMouse(moving)
            moverGlow:SetShown(moving)
            say(moving and "drag the compass, then type /lore move again to lock it" or "compass locked")
        end
    elseif cmd == "reset" then
        db.compassX, db.compassY = nil, nil
        layoutAll()
        refresh(false, true)
        say("compass back at the top centre")
    elseif cmd == "corner" then
        local c = rest:upper()
        if c == "TOPLEFT" or c == "TOPRIGHT" or c == "BOTTOMLEFT" or c == "BOTTOMRIGHT" then
            db.corner = c
            layoutAll()
            refresh(false, true)
            say("corner " .. c .. (db.style == "strip" and "" or " (used by the strip style)"))
        else
            say("usage: /lore corner topleft|topright|bottomleft|bottomright")
        end
    elseif cmd == "cell" then
        local n = tonumber(rest)
        local lo = db.style == "strip" and 1 or 2
        if n and n >= lo and n <= 4 then
            db.cell = math.floor(n)
            layoutAll()
            refresh(false, true)
            say("cell size " .. db.cell .. " px")
        else
            say("usage: /lore cell " .. lo .. "-4")
        end
    elseif cmd == "buttons" then
        db.buttons = not db.buttons
        layoutButtons()
        say("buttons " .. (db.buttons and "shown" or "hidden"))
    elseif cmd == "auto" then
        db.autoLocation = not db.autoLocation
        say("auto Location on subzone change " .. (db.autoLocation and "on" or "off"))
    elseif cmd == "live" then
        db.live = not db.live
        refresh(false, true)
        say(db.live and "live: the signal updates twice a second"
            or ("events: the signal updates on commands, new subzones and every " .. db.heartbeat .. " s"))
    elseif cmd == "status" then
        say(("map %d instance %d subzone %q npc %d quests %d counter %d mode %d flags %d"):format(
            state.uiMapID or 0, state.instanceID or 0, lastSubzoneText or "", state.npcId or 0,
            #state.quests, state.counter, state.mode, state.flags or 0))
        local function cvar(name)
            local ok, v = pcall(GetCVar, name)
            return ok and v or "?"
        end
        say(("style %s cell %d %s; video gamma %s brightness %s contrast %s (the reader adjusts)"):format(
            db.style, db.cell, db.live and "live" or "events", cvar("Gamma"), cvar("Brightness"), cvar("Contrast")))
    else
        say("/lore inspect | loc | npc | status | show | hide | buttons | style compass|strip | move | reset"
            .. " | corner <c> | cell <n> | auto | live")
    end
end

ns.Core = { refresh = refresh, trigger = trigger, state = state, render = render, armInspect = armInspect }
