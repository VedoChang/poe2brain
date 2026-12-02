-- SPDX-License-Identifier: GPL-3.0-only
-- Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
-- modules/helpers.lua
-- Numeric, string, XML, slot, base64, zlib deflate/inflate, and build lifecycle helpers.

return function(ctx)
	local ffi = ctx.ffi
	local dkjson = ctx.dkjson
	local stdout = ctx.stdout

	-- ============================================================================
	-- JSON & Framing Helpers
	-- ============================================================================

	local function jsonObj(tbl)
		tbl = tbl or {}
		if next(tbl) == nil then
			return setmetatable(tbl, { __jsontype = "object" })
		end
		return tbl
	end

	local function writeFrame(payload)
		local encoded, err = dkjson.encode(payload)
		if not encoded then
			encoded = dkjson.encode({
				jsonrpc = "2.0",
				id = payload and payload.id or dkjson.null,
				error = { code = -32603, message = "JSON encode error: " .. tostring(err) },
			})
		end
		stdout:write(encoded, "\n")
		stdout:flush()
	end

	-- ============================================================================
	-- Zlib FFI Deflate / Inflate (PoB2 share codes & Timeless Jewel LUTs)
	-- ============================================================================

	local function loadZlib()
		local candidates = {}
		local explicit = os.getenv("POB2_ZLIB_PATH")
		if explicit and explicit ~= "" then
			candidates[#candidates + 1] = explicit
		end
		if ffi.os == "Windows" then
			candidates[#candidates + 1] = "../runtime/zlib1.dll"
			candidates[#candidates + 1] = "zlib1"
			candidates[#candidates + 1] = "../runtime/z.dll"
		end
		candidates[#candidates + 1] = "z"
		candidates[#candidates + 1] = "libz.dylib"
		candidates[#candidates + 1] = "libz.so.1"
		candidates[#candidates + 1] = "../runtime/zlib1.dll"
		candidates[#candidates + 1] = "zlib1"
		for _, name in ipairs(candidates) do
			local ok, lib = pcall(ffi.load, name)
			if ok and lib then
				return lib
			end
		end
		return nil
	end

	local zlib = loadZlib()
	local zlibVer = zlib and ffi.string(zlib.zlibVersion()) or "1.2.11"

	local function realDeflate(dataStr, isGzip)
		if not zlib then
			error("zlib FFI unavailable", 0)
		end
		local n = #dataStr
		local strm = ffi.new("pob2_z_stream")
		-- _SimpleGraphic.def.lua contract: ZLib header (wbits=15) by default, Gzip (wbits=31) when isGzip=true.
		local wbits = isGzip and (15 + 16) or 15
		local ret = zlib.deflateInit2_(strm, 9, 8, wbits, 8, 0, zlibVer, ffi.sizeof(strm))
		if ret ~= 0 then
			error("deflateInit2_ failed with code " .. tostring(ret), 0)
		end
		local inBuf = ffi.new("uint8_t[?]", n + 1)
		if n > 0 then
			ffi.copy(inBuf, dataStr, n)
		end
		strm.next_in = inBuf
		strm.avail_in = n
		local bufSize = 65536
		local outBuf = ffi.new("uint8_t[?]", bufSize)
		local chunks = {}
		repeat
			strm.next_out = outBuf
			strm.avail_out = bufSize
			ret = zlib.deflate(strm, 4) -- Z_FINISH = 4
			if ret < 0 then
				zlib.deflateEnd(strm)
				error("deflate failed with code " .. tostring(ret), 0)
			end
			local have = bufSize - strm.avail_out
			if have > 0 then
				chunks[#chunks + 1] = ffi.string(outBuf, have)
			end
		until ret == 1 -- Z_STREAM_END = 1
		zlib.deflateEnd(strm)
		-- Pin FFI buffers across the entire zlib C stream lifecycle so LuaJIT GC cannot collect them early!
		if inBuf == nil or outBuf == nil then error("unreachable") end
		return table.concat(chunks)
	end

	local function realInflate(dataStr)
		if not zlib then
			error("zlib FFI unavailable", 0)
		end
		local n = #dataStr
		local strm = ffi.new("pob2_z_stream")
		-- windowBits = 15 + 32 (47) auto-detects ZLib (0x78..) and Gzip (0x1f 0x8b) headers.
		local ret = zlib.inflateInit2_(strm, 15 + 32, zlibVer, ffi.sizeof(strm))
		if ret ~= 0 then
			ret = zlib.inflateInit2_(strm, -15, zlibVer, ffi.sizeof(strm))
			if ret ~= 0 then
				error("inflateInit2_ failed with code " .. tostring(ret), 0)
			end
		end
		local inBuf = ffi.new("uint8_t[?]", n + 1)
		if n > 0 then
			ffi.copy(inBuf, dataStr, n)
		end
		strm.next_in = inBuf
		strm.avail_in = n
		local bufSize = 65536
		local outBuf = ffi.new("uint8_t[?]", bufSize)
		local chunks = {}
		local iterations = 0
		repeat
			strm.next_out = outBuf
			strm.avail_out = bufSize
			ret = zlib.inflate(strm, 0) -- Z_NO_FLUSH = 0
			if ret ~= 0 and ret ~= 1 then
				zlib.inflateEnd(strm)
				error("inflate failed with code " .. tostring(ret), 0)
			end
			local have = bufSize - strm.avail_out
			if have > 0 then
				chunks[#chunks + 1] = ffi.string(outBuf, have)
			end
			iterations = iterations + 1
			if iterations > 100000 then
				zlib.inflateEnd(strm)
				error("inflate exceeded iteration safety cap", 0)
			end
		until ret == 1 or (strm.avail_in == 0 and (bufSize - strm.avail_out) == 0)
		zlib.inflateEnd(strm)
		-- Pin FFI buffers across the entire zlib C stream lifecycle so LuaJIT GC cannot collect them early!
		if inBuf == nil or outBuf == nil then error("unreachable") end
		return table.concat(chunks)
	end

	-- ============================================================================
	-- Numeric, String, Base64, and Trade Stat Helpers
	-- ============================================================================

	local function safeNum(v, default)
		if type(v) ~= "number" then
			return default or 0
		end
		if v ~= v or v == math.huge or v == -math.huge then
			return default or 0
		end
		return v
	end

	local function minElementalMaxHit(out)
		local f = safeNum(out.FireMaximumHitTaken, 0)
		local c = safeNum(out.ColdMaximumHitTaken, 0)
		local l = safeNum(out.LightningMaximumHitTaken, 0)
		return math.min(f, c, l)
	end

	local function actorDpsStat(out)
		-- CalcOffence emits LifeLeechGainPerHit only in showAverage mode, including zero.
		-- In that mode CombinedDPS is based on damage per hit; TotalDPS carries the hit rate.
		return out.LifeLeechGainPerHit == nil and safeNum(out.CombinedDPS, 0) > 0
			and "CombinedDPS" or "TotalDPS"
	end

	local function stripPobColorCodes(val)
		if val == nil then return "" end
		local s = tostring(val)
		s = s:gsub("%^x%x%x%x%x%x%x", "")
		s = s:gsub("%^%d", "")
		return s
	end

	local function padBase64(b64)
		local rem = #b64 % 4
		if rem > 0 then
			b64 = b64 .. string.rep("=", 4 - rem)
		end
		return b64
	end

	local function splitPipeList(raw)
		if not raw or raw == "" then return nil end
		local out = {}
		for part in tostring(raw):gmatch("[^|]+") do
			out[#out + 1] = part
		end
		return #out > 0 and out or nil
	end

	local function joinPipeList(list)
		if type(list) ~= "table" or #list == 0 then return nil end
		return table.concat(list, "|")
	end

	-- Build lookup of TradeSiteStats id -> text for human-readable stat weight output.
	local tradeStatTextById
	local function getTradeStatTextMap()
		if tradeStatTextById then
			return tradeStatTextById
		end
		tradeStatTextById = {}
		local stats = ctx.tradeHelpers.getTradeStats() or {}
		for _, cat in ipairs(stats) do
			for _, entry in ipairs(cat.entries or {}) do
				if entry.id and entry.text then
					tradeStatTextById[entry.id] = entry.text
				end
			end
		end
		return tradeStatTextById
	end

	-- Default blank PoE2 base item per slot so empty slots still support TradeQueryGenerator.
	local DEFAULT_SLOT_BASES = {
		["Weapon 1"] = "Attuned Wand",
		["Weapon 2"] = "Hallowed Focus",
		["Weapon 1 Swap"] = "Attuned Wand",
		["Weapon 2 Swap"] = "Hallowed Focus",
		["Helmet"] = "Twig Circlet",
		["Body Armour"] = "Hexer's Robe",
		["Gloves"] = "Torn Gloves",
		["Boots"] = "Straw Sandals",
		["Amulet"] = "Amber Amulet",
		["Ring 1"] = "Gold Ring",
		["Ring 2"] = "Gold Ring",
		["Ring 3"] = "Gold Ring",
		["Belt"] = "Rawhide Belt",
		["Flask 1"] = "Lesser Life Flask",
		["Flask 2"] = "Lesser Mana Flask",
		["Charm 1"] = "Thawing Charm",
		["Charm 2"] = "Staunching Charm",
		["Charm 3"] = "Grounding Charm",
	}

	-- ============================================================================
	-- XML Packing & Build Lifecycle Helpers (strictly 1 active Build!)
	-- ============================================================================

	local function closeAllPopups()
		local mainObj = ctx.mainObj
		while mainObj.popups and mainObj.popups[1] do
			mainObj:ClosePopup()
		end
	end

	local function packXml(xmlText)
		local raw = tostring(xmlText or "")
		if zlib and #raw > 0 then
			local ok, compressed = pcall(realDeflate, raw, false)
			if ok and compressed then
				return { z = compressed, len = #raw }
			end
		end
		return { raw = raw, len = #raw }
	end

	local function unpackXml(packed)
		if type(packed) == "string" then
			return packed
		end
		if type(packed) ~= "table" then
			return ""
		end
		if packed.raw ~= nil then
			return packed.raw
		end
		if packed.z ~= nil then
			return realInflate(packed.z)
		end
		return ""
	end

	local function packedXmlBytes(packed)
		if type(packed) == "table" and type(packed.len) == "number" then
			return packed.len
		end
		if type(packed) == "string" then
			return #packed
		end
		return 0
	end

	local function teardownActiveBuild()
		local mainObj = ctx.mainObj
		closeAllPopups()
		if GlobalCache and GlobalCache.cachedData then
			wipeGlobalCache()
		end
		if mainObj.onFrameFuncs then
			wipeTable(mainObj.onFrameFuncs)
		end
		local b = mainObj.modes["BUILD"]
		if b then
			b.unsaved = false
			b.abortSave = true
			pcall(function()
				if b.Shutdown then b:Shutdown() end
			end)
			mainObj.mode = nil
			if b.controls then wipeTable(b.controls) end
			if b.xmlSectionList then wipeTable(b.xmlSectionList) end
			b.calcsTab = nil
			b.itemsTab = nil
			b.treeTab = nil
			b.skillsTab = nil
			b.configTab = nil
			b.importTab = nil
			b.partyTab = nil
			b.compareTab = nil
			b.notesTab = nil
			b.spec = nil
			b.savers = nil
			b.legacyLoaders = nil
			b.sidebarBreakdownData = nil
			b.breakdownInputs = nil
		end
		ctx.build = nil
		collectgarbage("collect")
	end

	local function refreshBuild()
		local mainObj = ctx.mainObj
		local build = mainObj.modes["BUILD"]
		ctx.build = build
		-- Keep viewMode off "TREE" so OnFrame skips treeTab:Draw and Calcs:getMiscCalculator
		-- respects useFullDPS == false instead of forcing calcFullDPS on every node pass!
		build.viewMode = "NOTES"
		build.modFlag = true
		build.buildFlag = true
		runCallback("OnFrame")
		closeAllPopups()
	end

	local function resetEngineToNewBuild(buildName)
		local mainObj = ctx.mainObj
		teardownActiveBuild()
		mainObj:SetMode("BUILD", false, buildName or "Unnamed Build")
		runCallback("OnFrame")
		closeAllPopups()
		local build = mainObj.modes["BUILD"]
		ctx.build = build
		build.viewMode = "NOTES"
		collectgarbage("collect")
	end

	local function setPoe2BrainMeta(fields)
		local build = ctx.build
		local cur = build.savers.Poe2Brain or {}
		for k, v in pairs(fields) do
			cur[k] = v
		end
		cur.Save = function(self, node)
			node.attrib = {
				sourceSocketGroup = self.sourceSocketGroup and tostring(self.sourceSocketGroup) or nil,
				confirmed = self.confirmed and "true" or nil,
				unresolvedEquipment = joinPipeList(self.unresolvedEquipment),
				unplacedChakraRunes = joinPipeList(self.unplacedChakraRunes),
				ambiguousGrantedSkills = joinPipeList(self.ambiguousGrantedSkills),
			}
		end
		if cur.sourceSocketGroup or cur.confirmed or cur.unresolvedEquipment or cur.unplacedChakraRunes or cur.ambiguousGrantedSkills then
			build.savers.Poe2Brain = cur
		else
			build.savers.Poe2Brain = nil
		end
	end

	local function rememberSourceSkillGroup(index, confirmed)
		setPoe2BrainMeta({ sourceSocketGroup = index, confirmed = confirmed })
	end

	local function loadEngineFromXML(xmlText, buildName)
		local mainObj = ctx.mainObj
		teardownActiveBuild()
		mainObj:SetMode("BUILD", false, buildName or "Imported Build", xmlText)
		runCallback("OnFrame")
		closeAllPopups()
		local build = mainObj.modes["BUILD"]
		ctx.build = build
		build.viewMode = "NOTES"
		local remap = ctx.bindImportedGrantedSkills()
		local savedGroup, sourceGroup, confirmed, unresolvedEq, unplacedChakra, ambiguousGrants
		for _, node in ipairs(build.xmlSectionList) do
			if node.elem == "Build" then
				savedGroup = tonumber(node.attrib.mainSkillIndex) or tonumber(node.attrib.mainSocketGroup)
			elseif node.elem == "Poe2Brain" then
				sourceGroup = tonumber(node.attrib.sourceSocketGroup)
				confirmed = node.attrib.confirmed == "true"
				unresolvedEq = splitPipeList(node.attrib.unresolvedEquipment)
				unplacedChakra = splitPipeList(node.attrib.unplacedChakraRunes)
				ambiguousGrants = splitPipeList(node.attrib.ambiguousGrantedSkills)
			end
		end
		sourceGroup = sourceGroup or savedGroup
		if remap and sourceGroup then sourceGroup = remap[sourceGroup] end
		local keepSource = (sourceGroup and (confirmed or sourceGroup ~= build.mainSocketGroup)) and sourceGroup or nil
		if keepSource or unresolvedEq or unplacedChakra or ambiguousGrants then
			local cur = build.savers.Poe2Brain or {}
			setPoe2BrainMeta({
				sourceSocketGroup = keepSource,
				confirmed = confirmed or nil,
				unresolvedEquipment = unresolvedEq or cur.unresolvedEquipment,
				unplacedChakraRunes = unplacedChakra or cur.unplacedChakraRunes,
				ambiguousGrantedSkills = ambiguousGrants or cur.ambiguousGrantedSkills,
			})
		end
		collectgarbage("collect")
	end

	local function saveEngineToXML()
		local build = ctx.mainObj.modes["BUILD"]
		ctx.build = build
		return build:SaveDB("slot-snapshot")
	end

	-- ============================================================================
	-- Named Slot Helpers
	-- ============================================================================

	local function setSlotXml(slotEntry, xmlText, syncTag)
		slotEntry.packed = packXml(xmlText)
		slotEntry.syncTag = syncTag
	end

	local function getSlotXml(slotEntry)
		return unpackXml(slotEntry.packed)
	end

	local function normalizeSlotName(params, key)
		local s = params and params[key or "slot"]
		if s == nil or s == "" then
			return ctx.activeSlot
		end
		s = tostring(s)
		if not s:match("^[%w_%-%.\128-\255]+$") then
			error("Invalid slot name '" .. s .. "' (use alphanumeric, _, -, .)", 0)
		end
		return s
	end

	local function ensureSlot(slotName, createIfMissing)
		local slots = ctx.slots
		if slotName == ctx.activeSlot and slots[slotName] then
			return slots[slotName]
		end
		-- Save outgoing active slot as compact compressed XML before tearing down active Build
		if ctx.activeSlot and slots[ctx.activeSlot] then
			setSlotXml(slots[ctx.activeSlot], saveEngineToXML(), slots[ctx.activeSlot].syncTag)
		end
		if not slots[slotName] then
			if createIfMissing == false then
				error("Unknown slot '" .. tostring(slotName) .. "'", 0)
			end
			resetEngineToNewBuild(slotName)
			slots[slotName] = {
				name = slotName,
				packed = packXml(saveEngineToXML()),
				rev = 1,
				undoStack = {},
				redoStack = {},
			}
			ctx.activeSlot = slotName
			return slots[slotName]
		end
		local targetXml = getSlotXml(slots[slotName])
		loadEngineFromXML(targetXml, slotName)
		targetXml = nil
		ctx.activeSlot = slotName
		collectgarbage("collect")
		return slots[slotName]
	end

	local function pushUndoSnapshot(slotEntry)
		local snap = packXml(saveEngineToXML())
		table.insert(slotEntry.undoStack, snap)
		if #slotEntry.undoStack > ctx.MAX_HISTORY then
			table.remove(slotEntry.undoStack, 1)
		end
		slotEntry.redoStack = {}
	end

	local function finalizeSlotMutation(slotEntry)
		refreshBuild()
		slotEntry.rev = (slotEntry.rev or 1) + 1
		setSlotXml(slotEntry, saveEngineToXML())
	end

	-- ============================================================================
	-- Custom Mods, Gem/Node/Item Parsing, Character & Slot Replacement Helpers
	-- ============================================================================

	local function getActiveCustomModsText()
		local build = ctx.build
		local ct = build and build.configTab
		local activeSet = ct and ct.configSets and ct.configSets[ct.activeConfigSetId]
		local parts = {}
		if activeSet and type(activeSet.customModsList) == "table" then
			for _, block in ipairs(activeSet.customModsList) do
				if block.enabled ~= false and type(block.text) == "string" then
					local trimmed = block.text:match("^%s*(.-)%s*$")
					if trimmed ~= "" then
						parts[#parts + 1] = trimmed
					end
				end
			end
		end
		if #parts > 0 then
			return table.concat(parts, "\n")
		end
		local legacy = ct and ct.input and ct.input.customMods
		if type(legacy) == "string" then
			return legacy:match("^%s*(.-)%s*$")
		end
		return ""
	end

	local function setActiveCustomModsText(txt)
		local build = ctx.build
		local clean = tostring(txt or "")
		local ct = build and build.configTab
		if not ct then return end
		local activeSet = ct.configSets and ct.configSets[ct.activeConfigSetId]
		if activeSet then
			activeSet.customModsList = {
				{ title = "Default", enabled = true, text = clean },
			}
		end
		if ct.input then
			ct.input.customMods = nil
		end
	end

	-- Build reverse map for GGG .build passive stringId -> nodeId on a spec
	local function buildStringIdMap(spec)
		local map = {}
		for nodeId, node in pairs(spec.nodes or {}) do
			if type(node) == "table" and node.stringId and type(nodeId) == "number" and nodeId < 65536 then
				map[node.stringId] = nodeId
				map[node.stringId:lower()] = nodeId
			end
		end
		return map
	end

	-- Build reverse map for GGG .build gem gameId/name -> gemData
	local gemLookupCache
	local function findGemDataByIdentifier(ident)
		if not ident or ident == "" then
			return nil
		end
		if not gemLookupCache then
			gemLookupCache = { byGameId = {}, byName = {}, byId = {} }
			for gemId, gemData in pairs(ctx.build.data.gems or {}) do
				gemLookupCache.byId[gemId] = gemData
				gemLookupCache.byId[gemId:lower()] = gemData
				if gemData.gameId then
					gemLookupCache.byGameId[gemData.gameId] = gemData
					gemLookupCache.byGameId[gemData.gameId:lower()] = gemData
				end
				if gemData.name then
					gemLookupCache.byName[gemData.name:lower()] = gemData
				end
			end
		end
		local low = tostring(ident):lower()
		return gemLookupCache.byGameId[ident]
			or gemLookupCache.byGameId[low]
			or gemLookupCache.byId[ident]
			or gemLookupCache.byId[low]
			or gemLookupCache.byName[low]
			or gemLookupCache.byName[low .. " iii"]
			or gemLookupCache.byName[low .. " ii"]
			or gemLookupCache.byName[low .. " i"]
	end

	local function parseAdditionalTextLevelQuality(text, isSupport)
		local lvl = isSupport and 1 or 20
		local qual = 0
		if type(text) == "string" and text ~= "" then
			local lMatch = text:match("[Ll]evel%s+(%d+)")
			if lMatch then lvl = tonumber(lMatch) or lvl end
			local qMatch = text:match("(%d+)%%%s+[Qq]uality")
			if qMatch then qual = tonumber(qMatch) or qual end
		end
		return lvl, qual
	end

	local function reconstructItemRawFromBuildNote(noteText)
		if type(noteText) ~= "string" or noteText == "" then
			return nil
		end
		if noteText:match("^%s*Rarity:%s*%a+") or noteText:match("\nRarity:%s*%a+") then
			return noteText
		end
		-- Reconstruct from BuildExportPoE2.ItemAdditionalText PoE2 markup:
		-- e.g. "<rare>{<b>{Storm Spire\nAttuned Wand}}\n<crafted>{+80 to maximum Mana}..."
		local rarity = "RARE"
		local firstTag = noteText:match("^<([^>]+)>")
		if firstTag then
			local low = firstTag:lower()
			if low:find("unique") or low:find("af6025") or low:find("175,96,37") then
				rarity = "UNIQUE"
			elseif low:find("magic") or low:find("8888ff") or low:find("136,136,255") then
				rarity = "MAGIC"
			elseif low:find("normal") or low:find("c8c8c8") then
				rarity = "NORMAL"
			end
		end
		local cleaned = noteText
		-- Repeatedly unwrap <tag>{inner} from innermost braces outward.
		local changed = true
		local guard = 0
		while changed and guard < 20 do
			local nextStr, count = cleaned:gsub("<[^>]+>{([^{}]*)}", "%1")
			changed = (count > 0)
			cleaned = nextStr
			guard = guard + 1
		end
		cleaned = cleaned:gsub("<[^>]+>", ""):gsub("[{}]", "")
		local lines = {}
		for line in cleaned:gmatch("[^\r\n]+") do
			local trimmed = line:match("^%s*(.-)%s*$")
			if trimmed ~= "" then
				lines[#lines + 1] = trimmed
			end
		end
		if #lines == 0 then
			return nil
		end
		-- Check whether line 1 or line 2 is a known PoE2 base item
		local baseIdx = nil
		for i = 1, math.min(3, #lines) do
			if ctx.build.data.itemBases[lines[i]] then
				baseIdx = i
				break
			end
		end
		if not baseIdx then
			return nil
		end
		local outLines = { "Rarity: " .. rarity }
		if baseIdx == 1 then
			if rarity == "RARE" or rarity == "UNIQUE" then
				outLines[#outLines + 1] = "Imported Item"
			end
			outLines[#outLines + 1] = lines[1]
		else
			outLines[#outLines + 1] = lines[1]
			outLines[#outLines + 1] = lines[baseIdx]
		end
		outLines[#outLines + 1] = "Implicits: 0"
		for i = baseIdx + 1, #lines do
			outLines[#outLines + 1] = lines[i]
		end
		return table.concat(outLines, "\n")
	end

	local function applyCharacterOptions(params)
		if not params then return end
		local build = ctx.build
		local tree = build.spec and build.spec.tree
		if params.className and tree then
			local targetClass = tostring(params.className):lower()
			local matchedCid
			for cid, c in pairs(tree.classes or {}) do
				if type(c) == "table" and c.name and c.name:lower() == targetClass then
					matchedCid = cid
					break
				end
			end
			if not matchedCid then
				error("Unknown PoE2 class '" .. tostring(params.className) .. "'", 0)
			end
			build.spec:SelectClass(matchedCid)
		end
		if params.ascendancy and tree then
			local targetAsc = tostring(params.ascendancy):lower()
			if targetAsc == "none" or targetAsc == "" then
				build.spec:SelectAscendClass(0)
			else
				local c = tree.classes[build.spec.curClassId]
				local matchedAid
				for aid, a in ipairs((c and c.classes) or {}) do
					if (a.name and a.name:lower() == targetAsc) or (a.internalId and a.internalId:lower() == targetAsc) then
						matchedAid = aid
						break
					end
				end
				if not matchedAid then
					-- Also allow matching ascendancy directly without passing className first!
					for cid, cls in pairs(tree.classes or {}) do
						if type(cls) == "table" and cls.classes then
							for aid, a in ipairs(cls.classes) do
								if (a.name and a.name:lower() == targetAsc) or (a.internalId and a.internalId:lower() == targetAsc) then
									build.spec:SelectClass(cid)
									matchedAid = aid
									break
								end
							end
						end
						if matchedAid then break end
					end
				end
				if not matchedAid then
					error("Unknown PoE2 ascendancy '" .. tostring(params.ascendancy) .. "'", 0)
				end
				build.spec:SelectAscendClass(matchedAid)
			end
		end
		if params.level ~= nil then
			local lvl = tonumber(params.level)
			if not lvl or lvl < 1 or lvl > 100 then
				error("Invalid character level (must be 1..100)", 0)
			end
			build.characterLevel = math.floor(lvl)
			build.characterLevelAutoMode = false
		end
		if params.name and params.name ~= "" then
			build.buildName = tostring(params.name)
		end
	end

	local function replaceSlotBuild(slotName, loadBuild, errorPrefix, syncTag)
		local previousXml, previousName = saveEngineToXML(), ctx.build.buildName
		local ok, importedXml = pcall(function()
			loadBuild()
			return saveEngineToXML()
		end)
		if not ok then
			loadEngineFromXML(previousXml, previousName)
			error(errorPrefix .. ": " .. tostring(importedXml), 0)
		end
		local slots = ctx.slots
		if ctx.activeSlot ~= slotName then
			setSlotXml(slots[ctx.activeSlot], previousXml, slots[ctx.activeSlot] and slots[ctx.activeSlot].syncTag)
		end
		local entry = slots[slotName]
		if entry then
			local prevPacked = (ctx.activeSlot == slotName) and packXml(previousXml) or entry.packed
			if prevPacked then
				table.insert(entry.undoStack, prevPacked)
				if #entry.undoStack > ctx.MAX_HISTORY then
					table.remove(entry.undoStack, 1)
				end
			end
			entry.redoStack = {}
			entry.rev = (entry.rev or 1) + 1
		else
			entry = {
				name = slotName,
				packed = nil,
				rev = 1,
				undoStack = {},
				redoStack = {},
			}
			slots[slotName] = entry
		end
		ctx.activeSlot = slotName
		setSlotXml(entry, importedXml, syncTag)
		collectgarbage("collect")
		return {
			slot = slotName,
			rev = entry.rev,
			character = ctx.extractCharacterInfo(),
			stats = ctx.extractStatsTable(),
		}
	end

	local function resolveCompatibleSlot(item, explicitSlot)
		local build = ctx.build
		if explicitSlot and explicitSlot ~= "" then
			if not build.itemsTab.slots[explicitSlot] then
				error("Unknown equipment slot '" .. tostring(explicitSlot) .. "'", 0)
			end
			return explicitSlot
		end
		local okP, primary = pcall(function() return item:GetPrimarySlot() end)
		if okP and primary and build.itemsTab.slots[primary] then
			return primary
		end
		for _, slotCtrl in ipairs(build.itemsTab.orderedSlots or {}) do
			if build.itemsTab:IsItemValidForSlot(item, slotCtrl.slotName) then
				return slotCtrl.slotName
			end
		end
		error("Could not auto-detect compatible slot for item base '" .. tostring(item.baseName) .. "'", 0)
	end

	-- Export onto shared context table
	ctx.jsonObj = jsonObj
	ctx.writeFrame = writeFrame
	ctx.zlib = zlib
	ctx.zlibVer = zlibVer
	ctx.realDeflate = realDeflate
	ctx.realInflate = realInflate
	ctx.safeNum = safeNum
	ctx.minElementalMaxHit = minElementalMaxHit
	ctx.actorDpsStat = actorDpsStat
	ctx.stripPobColorCodes = stripPobColorCodes
	ctx.padBase64 = padBase64
	ctx.splitPipeList = splitPipeList
	ctx.joinPipeList = joinPipeList
	ctx.getTradeStatTextMap = getTradeStatTextMap
	ctx.DEFAULT_SLOT_BASES = DEFAULT_SLOT_BASES
	ctx.closeAllPopups = closeAllPopups
	ctx.packXml = packXml
	ctx.unpackXml = unpackXml
	ctx.packedXmlBytes = packedXmlBytes
	ctx.teardownActiveBuild = teardownActiveBuild
	ctx.refreshBuild = refreshBuild
	ctx.resetEngineToNewBuild = resetEngineToNewBuild
	ctx.setPoe2BrainMeta = setPoe2BrainMeta
	ctx.rememberSourceSkillGroup = rememberSourceSkillGroup
	ctx.loadEngineFromXML = loadEngineFromXML
	ctx.saveEngineToXML = saveEngineToXML
	ctx.setSlotXml = setSlotXml
	ctx.getSlotXml = getSlotXml
	ctx.normalizeSlotName = normalizeSlotName
	ctx.ensureSlot = ensureSlot
	ctx.pushUndoSnapshot = pushUndoSnapshot
	ctx.finalizeSlotMutation = finalizeSlotMutation
	ctx.getActiveCustomModsText = getActiveCustomModsText
	ctx.setActiveCustomModsText = setActiveCustomModsText
	ctx.buildStringIdMap = buildStringIdMap
	ctx.findGemDataByIdentifier = findGemDataByIdentifier
	ctx.parseAdditionalTextLevelQuality = parseAdditionalTextLevelQuality
	ctx.reconstructItemRawFromBuildNote = reconstructItemRawFromBuildNote
	ctx.applyCharacterOptions = applyCharacterOptions
	ctx.replaceSlotBuild = replaceSlotBuild
	ctx.resolveCompatibleSlot = resolveCompatibleSlot
end
