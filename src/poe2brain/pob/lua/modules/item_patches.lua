-- SPDX-License-Identifier: GPL-3.0-only
-- Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
-- modules/item_patches.lua
-- PoB2 class patches (PassiveSpec attribute override, Item:ParseRaw rune/skill cleanup,
-- Item:BuildModList zero-Spirit item-granted skill hook), Chakra rune normalization,
-- build import/export (XML, share codes, GGG .build / character JSON), and equip/unequip.

return function(ctx)
	local common = ctx.common
	local data = ctx.data
	local dkjson = ctx.dkjson
	local methods = ctx.methods

	-- ============================================================================
	-- Engine Class Patches
	-- ============================================================================

	-- A recursive copy of a ModStore proxy writes through its __newindex into the shared
	-- tree. Attribute overrides only need their own node fields and mutable stat lines.
	function common.classes.PassiveSpec:SwitchAttributeNode(nodeId, attributeIndex)
		local base = self.tree.nodes[nodeId]
		if base and base.isAttribute then
			local override = copyTableSafe(base, true, true)
			override.__index = override
			self:ReplaceNode(override, base.options[attributeIndex])
			override.sd = copyTable(override.sd, true)
			self.tree:ProcessStats(override)
			self.hashOverrides[nodeId] = override
		end
	end

	-- Some character exporters count granted skill gems alongside socketed augments.
	-- One unknown rune makes PoB infer rune effects from the already-scaled item text.
	do
		local parseRaw = common.classes.Item.ParseRaw
		function common.classes.Item:ParseRaw(raw, rarity, highQuality)
			local skillCount = 0
			local hasUnknownAugment = false
			raw = raw:gsub("\n[ \t]*Rune:[ \t]*([^\r\n]+)", function(value)
				local name = value:match("^(.-)%s*$")
				if name ~= "None" and not data.itemMods.Runes[name] then
					if data.gemForBaseName[name:lower()] then
						skillCount = skillCount + 1
						return ""
					end
					hasUnknownAugment = true
				end
			end)
			if skillCount > 0 then
				raw = raw:gsub("\n[ \t]*Sockets:[ \t]*([SJ \t]+)", function(sockets)
					local kept = {}
					for socket in sockets:gmatch("[SJ]") do
						if socket == "S" and skillCount > 0 then
							skillCount = skillCount - 1
						else
							kept[#kept + 1] = socket
						end
					end
					return #kept > 0 and "\nSockets: " .. table.concat(kept, " ") or ""
				end)
			end
			parseRaw(self, raw, rarity, highQuality)
			if hasUnknownAugment then
				-- PoB and the game serialize rune lines with their socket effect already applied.
				for _, line in ipairs(self.runeModLines) do
					line.socketedRuneEffectAlreadyApplied = true
				end
				self:BuildModList()
			end
		end
	end

	-- Item-granted non-fromItem persistent skills (e.g. Sands of Silk Blink, Coming Calamity Heralds,
	-- Cospri's Will Withering Presence, Lament/Portent/Absent Amulets) carry zero base Spirit reservation
	-- in PoE2 0.5.5 while still honoring linked support ExtraSpirit modifiers.
	do
		local buildModList = common.classes.Item.BuildModList
		function common.classes.Item:BuildModList(...)
			buildModList(self, ...)
			for _, granted in ipairs(self.grantedSkills or {}) do
				if granted.noReservation == nil and granted.skillId then
					local ge = data.skills[granted.skillId]
					if ge and not ge.fromItem then
						granted.noReservation = true
					end
				end
			end
		end
	end

	-- ============================================================================
	-- Chakra Rune Normalization
	-- ============================================================================

	-- Some character exporters retain the rune item IDs but omit the Chakra coordinates.
	-- Recover native RuneSlots when every legal placement gives the same modifiers; otherwise
	-- preserve the character import and surface the unplaced Chakra runes for confirmation.
	local function restoreChakraRunes(itemSet, items, runeItems, itemsTab)
		local runes, occupied = {}, {}
		for index = #itemSet, 1, -1 do
			local node = itemSet[index]
			local attr = node.attrib
			if node.elem == "Slot" and attr.name == "Chakra" and attr.itemId ~= "0" then
				local item = items[attr.itemId]
				local runeName
				if item and item[1] then
					for line in item[1]:gmatch("[^\r\n]+") do
						local name = line:match("^%s*(.-)%s*$")
						if data.itemMods.Runes[name] then runeName = name break end
					end
				end
				table.insert(runes, 1, runeName or ("Chakra item #" .. tostring(attr.itemId)))
				if item then runeItems[item] = true end
				table.remove(itemSet, index)
			elseif node.elem == "RuneSlot" and itemsTab.runeSlots[attr.slotName] then
				occupied[attr.slotName] = (attr.runeName or "None") ~= "None"
			end
		end
		if #runes == 0 then return false, nil end

		for _, name in ipairs(runes) do
			if not data.itemMods.Runes[name] then
				return true, runes
			end
		end

		local assignment, effects = {}, {}
		local solution, signature, ambiguous = nil, nil, false
		local function place(index)
			if ambiguous then return end
			if index > #runes then
				local sorted = { unpack(effects) }
				table.sort(sorted)
				local key = table.concat(sorted, "\n")
				if signature and signature ~= key then
					ambiguous = true
					return
				end
				if not solution then solution, signature = { unpack(assignment) }, key end
				return
			end
			local triedGroup = {}
			for _, slotName in ipairs(itemsTab.runeSlotOrder) do
				local slotGroup = slotName:gsub(" #%d+$", "")
				if not occupied[slotName] and not triedGroup[slotGroup] then
					for _, rune in ipairs(itemsTab.runeSlots[slotName].list) do
						if rune.name == runes[index] then
							triedGroup[slotGroup] = true
							assignment[index], effects[index] = slotName, rune.name .. ":" .. rune.slot
							occupied[slotName] = true
							place(index + 1)
							occupied[slotName] = nil
							if ambiguous then return end
						end
					end
				end
			end
		end
		place(1)
		if ambiguous or not solution then
			return true, runes
		end
		for index, name in ipairs(runes) do
			table.insert(itemSet, { elem = "RuneSlot", attrib = { slotName = solution[index], runeName = name } })
		end
		return true, nil
	end

	local function normalizeCharacterRunes(document)
		local changed = false
		local unplaced = {}
		for _, section in ipairs(document[1]) do
			if section.elem == "Items" then
				local items, runeItems = {}, {}
				for _, node in ipairs(section) do
					if node.elem == "Item" then items[node.attrib.id] = node end
				end
				for _, node in ipairs(section) do
					if node.elem == "ItemSet" then
						local didChange, skipped = restoreChakraRunes(node, items, runeItems, ctx.build.itemsTab)
						if didChange then changed = true end
						if skipped then
							for _, r in ipairs(skipped) do unplaced[#unplaced + 1] = r end
						end
					end
				end
				for index = #section, 1, -1 do
					if runeItems[section[index]] then table.remove(section, index) end
				end
			end
		end
		return changed, (#unplaced > 0 and unplaced or nil)
	end

	-- ============================================================================
	-- GGG Build Planner & Character JSON Import / Export
	-- ============================================================================

	local function parsePlannerEquipment(doc)
		local build = ctx.build
		local slotMap = {}
		for slotName, mapping in pairs(build.data.buildFileInventorySlotMap) do
			local key = mapping.id .. ":" .. (mapping.slot_x or 0) .. ":" .. (mapping.slot_y or 0)
			slotMap[key] = slotName
		end
		local gear, occupied, unresolved = {}, {}, {}
		for _, field in ipairs({ "inventory_slots", "items" }) do
			local hints = doc[field] or {}
			if type(hints) ~= "table" or (#hints == 0 and next(hints)) then
				error("Expected an array of equipment slots in .build field " .. field, 0)
			end
			for index, hint in ipairs(hints) do
				local id = hint.inventory_id or (field .. "[" .. index .. "]")
				local key = id .. ":" .. (hint.slot_x or 0) .. ":" .. (hint.slot_y or 0)
				local slotName = slotMap[key]
				local text = ctx.reconstructItemRawFromBuildNote(hint.additional_text)
				local item = text and new("Item"):Item(text)
				if not (slotName and build.itemsTab.slots[slotName] and item and item.base) or occupied[slotName] then
					table.insert(unresolved, id)
				else
					occupied[slotName] = true
					table.insert(gear, { slot = slotName, item = item, note = hint.additional_text })
				end
			end
		end
		return gear, unresolved
	end

	local function loadPlannerBuild(doc, params, slotName, gear)
		ctx.resetEngineToNewBuild(doc.name or slotName)
		local build = ctx.build

		if doc.ascendancy and doc.ascendancy ~= "" then
			pcall(ctx.applyCharacterOptions, { ascendancy = doc.ascendancy })
		end
		if params.className or params.level then
			ctx.applyCharacterOptions({ className = params.className, level = params.level, name = doc.name })
		elseif doc.name and doc.name ~= "" then
			build.buildName = tostring(doc.name)
		end

		-- 1. Allocate passives
		local importedPassives = 0
		if type(doc.passives) == "table" then
			local stringMap = ctx.buildStringIdMap(build.spec)
			for _, p in ipairs(doc.passives) do
				local sid = type(p) == "string" and p or (type(p) == "table" and p.id)
				local wset = type(p) == "table" and tonumber(p.weapon_set) or nil
				local nodeId = sid and (stringMap[sid] or stringMap[tostring(sid):lower()])
				if nodeId and build.spec.nodes[nodeId] then
					local node = build.spec.nodes[nodeId]
					node.alloc = true
					if wset and wset > 0 then
						node.allocMode = wset
					end
					build.spec.allocNodes[nodeId] = node
					importedPassives = importedPassives + 1
				end
			end
			build.spec:BuildAllDependsAndPaths()
		end

		-- 2. Populate skills & support_skills
		local importedSkills = 0
		if type(doc.skills) == "table" then
			build.skillsTab.socketGroupList = {}
			for sIdx, sk in ipairs(doc.skills) do
				if type(sk) == "table" and sk.id then
					local activeData = ctx.findGemDataByIdentifier(sk.id)
					if activeData then
						local actLvl, actQual = ctx.parseAdditionalTextLevelQuality(sk.additional_text, false)
						local gemList = {
							{
								nameSpec = activeData.name or "",
								gemId = activeData.id,
								gemData = activeData,
								level = actLvl,
								quality = actQual,
								enabled = true,
							},
						}
						for _, sup in ipairs(sk.support_skills or {}) do
							local supId = type(sup) == "string" and sup or (type(sup) == "table" and sup.id)
							local supText = type(sup) == "table" and sup.additional_text or nil
							local supData = ctx.findGemDataByIdentifier(supId)
							if supData then
								local supLvl, supQual = ctx.parseAdditionalTextLevelQuality(supText, true)
								gemList[#gemList + 1] = {
									nameSpec = supData.name or "",
									gemId = supData.id,
									gemData = supData,
									level = supLvl,
									quality = supQual,
									enabled = true,
								}
							end
						end
						local group = {
							label = activeData.name or "",
							enabled = true,
							includeInFullDPS = (sIdx == 1),
							mainActiveSkill = 1,
							gemList = gemList,
						}
						table.insert(build.skillsTab.socketGroupList, group)
						build.skillsTab:ProcessSocketGroup(group)
						importedSkills = importedSkills + 1
					end
				end
			end
			if #build.skillsTab.socketGroupList > 0 then
				build.mainSocketGroup = 1
			end
		end

		for _, entry in ipairs(gear) do
			build.itemsTab.activeItemSet[entry.slot].note = entry.note
			build.itemsTab:AddItem(entry.item, true)
			build.itemsTab.slots[entry.slot]:SetSelItemId(entry.item.id)
		end
		ctx.refreshBuild()
		build = ctx.build
		for _, entry in ipairs(gear) do
			local tab = build.itemsTab
			if tab.slots[entry.slot].selItemId ~= entry.item.id or not tab:IsItemValidForSlot(entry.item, entry.slot) then
				error("Planner item '" .. entry.item.name .. "' cannot be equipped in " .. entry.slot, 0)
			end
		end
		return importedPassives, importedSkills
	end

	-- ============================================================================
	-- RPC Methods: Build Import / Export & Equipment Mutation
	-- ============================================================================

	methods.load_build_xml = function(params)
		if not params or type(params.xml) ~= "string" or params.xml == "" then
			error("params.xml (non-empty XML string) is required", 0)
		end
		local document, err = common.xml.ParseXML(params.xml)
		if err then
			error("Invalid PoB2 XML: " .. err, 0)
		end
		if not document[1] or document[1].elem ~= "PathOfBuilding2" then
			error("Expected a Path of Exile 2 build with a <PathOfBuilding2> root element.", 0)
		end
		local slotName = ctx.normalizeSlotName(params, "slot")
		local xml = params.xml
		local didNormalize, unplacedChakra = normalizeCharacterRunes(document)
		if didNormalize then xml = assert(common.xml.ComposeXML(document[1])) end
		return ctx.replaceSlotBuild(slotName, function()
			ctx.loadEngineFromXML(xml, params.name or slotName)
			if unplacedChakra then
				ctx.setPoe2BrainMeta({ unplacedChakraRunes = unplacedChakra })
			end
			if params.skillGroup then
				ctx.selectImportedSkillGroup(params.skillGroup)
			elseif not (ctx.build.savers.Poe2Brain and ctx.build.savers.Poe2Brain.confirmed) then
				ctx.autoResolveMainSocketGroupIfZeroDps()
			end
		end, "Could not load PoB2 build", params.syncTag)
	end

	methods.export_build_xml = function(params)
		local slotName = ctx.normalizeSlotName(params, "slot")
		ctx.ensureSlot(slotName, false)
		local xml = ctx.build:SaveDB("xml-export")
		return { slot = slotName, xml = xml, xmlBytes = #xml }
	end

	methods.load_build_code = function(params)
		if not params or type(params.code) ~= "string" or params.code == "" then
			error("params.code (PoB2 share code) is required", 0)
		end
		local cleaned = params.code:gsub("%s+", "")
		if cleaned:match("^https?://") then
			error("params.code looks like a URL; fetch the raw share code first and pass the base64url string", 0)
		end
		local stdB64 = ctx.padBase64(cleaned:gsub("%-", "+"):gsub("_", "/"))
		local compressed = ctx.base64.decode(stdB64)
		if not compressed or #compressed == 0 then
			error("Failed to base64-decode PoB2 share code", 0)
		end
		local xmlText, infErr = ctx.realInflate(compressed)
		if not xmlText then
			error("Failed to inflate PoB2 share code into valid XML: " .. tostring(infErr), 0)
		end
		return methods.load_build_xml({
			slot = params.slot,
			xml = xmlText,
			name = params.name,
			skillGroup = params.skillGroup,
		})
	end

	methods.export_build_code = function(params)
		local slotName = ctx.normalizeSlotName(params, "slot")
		ctx.ensureSlot(slotName, false)
		local xmlText = ctx.build:SaveDB("code")
		local compressed = ctx.realDeflate(xmlText, false)
		local code = ctx.base64.encode(compressed):gsub("%+", "-"):gsub("/", "_")
		return {
			slot = slotName,
			code = code,
			codeLength = #code,
			xmlBytes = #xmlText,
		}
	end

	methods.export_ggg_build = function(params)
		local slotName = ctx.normalizeSlotName(params, "slot")
		ctx.ensureSlot(slotName, false)
		local build = ctx.build
		local BuildExportPoE2 = ctx.BuildExportPoE2
		local metadata = {
			name = (params and params.name) or build.buildName or "Unnamed Build",
			author = (params and params.author) or "poe2brain",
			description = (params and params.description) or "",
			useGeneratedItemText = (params == nil or params.useGeneratedItemText ~= false),
		}
		local selection = {
			specIndex = build.treeTab.activeSpec,
			skillSetId = build.skillsTab.activeSkillSetId,
			itemSetId = build.itemsTab.activeItemSetId,
		}
		-- Guard against upstream BuildExportPoE2.lua:155 `gem.gemData?.grantedEffect.support`
		-- nil-deref when a legacy/unresolved gem has gem.gemData == nil.
		local savedGemLists = {}
		local skillSet = build.skillsTab.skillSets[selection.skillSetId]
		if skillSet and skillSet.socketGroupList then
			for gIdx, grp in ipairs(skillSet.socketGroupList) do
				if grp.gemList then
					savedGemLists[gIdx] = grp.gemList
					local filtered = {}
					for _, g in ipairs(grp.gemList) do
						if g.gemData and g.gemData.grantedEffect then
							filtered[#filtered + 1] = g
						end
					end
					grp.gemList = filtered
				end
			end
		end
		local okExp, jsonStr, exportErr = pcall(BuildExportPoE2.Export, build, metadata, selection)
		local tbl = okExp and jsonStr and BuildExportPoE2.BuildTable(build, metadata, selection) or nil
		if skillSet and skillSet.socketGroupList then
			for gIdx, origList in pairs(savedGemLists) do
				skillSet.socketGroupList[gIdx].gemList = origList
			end
		end
		if not okExp then
			error("BuildExportPoE2 threw error: " .. tostring(jsonStr), 0)
		end
		if not jsonStr then
			error("BuildExportPoE2 failed: " .. tostring(exportErr), 0)
		end
		return {
			slot = slotName,
			json = jsonStr,
			build = tbl,
		}
	end

	methods.load_ggg_build = function(params)
		if not params or (not params.json and not params.build) then
			error("params.json (GGG .build JSON string) or params.build (object) is required", 0)
		end
		local doc = params.build
		if type(doc) ~= "table" then
			local decoded, _, decErr = dkjson.decode(tostring(params.json))
			if not decoded or type(decoded) ~= "table" then
				error("Invalid GGG .build JSON: " .. tostring(decErr or "expected JSON object"), 0)
			end
			doc = decoded
		end

		local gear, unresolved = parsePlannerEquipment(doc)
		local slotName = ctx.normalizeSlotName(params, "slot")
		local importedPassives, importedSkills
		local result = ctx.replaceSlotBuild(slotName, function()
			importedPassives, importedSkills = loadPlannerBuild(doc, params, slotName, gear)
			if #unresolved > 0 then
				ctx.setPoe2BrainMeta({ unresolvedEquipment = unresolved })
			end
			if params.skillGroup then ctx.selectImportedSkillGroup(params.skillGroup) end
		end, "Could not load planner build")
		result.importedPassives = importedPassives
		result.importedSkills = importedSkills
		result.importedItems = #gear
		result.unresolvedEquipment = unresolved
		return result
	end

	methods.import_ggg_character_json = function(params)
		if type(params) ~= "table" or type(params.characterJson) ~= "string" or params.characterJson == "" then
			error("params.characterJson is required", 0)
		end
		local slotName = ctx.normalizeSlotName(params, "slot")
		local decoded, _, decErr = dkjson.decode(params.characterJson)
		if type(decoded) ~= "table" then
			error("Invalid GGG character JSON: " .. tostring(decErr or "decode failed"), 0)
		end
		local charData = type(decoded.character) == "table" and decoded.character or decoded
		if type(charData.class) ~= "string" or type(charData.level) ~= "number" then
			error("GGG character JSON is missing its class or level", 0)
		end
		-- GGG omits empty character sections; the native importer iterates those tables.
		charData.jewels = charData.jewels or {}
		charData.equipment = charData.equipment or {}
		charData.skills = charData.skills or {}
		charData.league = charData.league or ""
		charData.passives = charData.passives or { hashes = {}, specialisations = {}, skill_overrides = {}, jewel_data = {} }
		charData.passives.quest_stats = charData.passives.quest_stats or {}
		-- PoB's ImportItem consumes the deprecated numeric frame, including for socketed jewels.
		local frameTypes = { Normal = 0, Magic = 1, Rare = 2, Unique = 3, Relic = 9 }
		local function setItemFrames(items)
			for _, item in ipairs(items) do
				item.frameType = item.frameType or frameTypes[item.frameTypeId] or frameTypes[item.rarity]
				if item.socketedItems then setItemFrames(item.socketedItems) end
			end
		end
		setItemFrames(charData.equipment)
		setItemFrames(charData.jewels)
		local result = ctx.replaceSlotBuild(slotName, function()
			ctx.resetEngineToNewBuild(params.name or charData.name or slotName)
			ctx.build.importTab:ImportPassiveTreeAndJewels(charData)
			ctx.build.calcsTab:BuildOutput()
			ctx.build.importTab:ImportItemsAndSkills(charData)
			ctx.refreshBuild()
		end, "Could not import GGG character")
		return result.stats
	end

	methods.equip_item = function(params)
		if not params or type(params.itemText) ~= "string" or params.itemText == "" then
			error("params.itemText is required", 0)
		end
		local slotName = ctx.normalizeSlotName(params, "slot")
		local entry = ctx.ensureSlot(slotName, true)
		local build = ctx.build
		local item = new("Item"):Item(params.itemText)
		if not item or not item.base then
			error("Unrecognized PoE2 item base or malformed item text", 0)
		end
		local targetSlot = ctx.resolveCompatibleSlot(item, params.targetSlot)
		if build.itemsTab.slots[targetSlot].nodeId and not build.itemsTab:IsItemValidForSlot(item, targetSlot) then
			error("Item '" .. item.baseName .. "' does not fit passive socket '" .. targetSlot .. "'", 0)
		end
		ctx.pushUndoSnapshot(entry)
		build.itemsTab:AddItem(item, true)
		build.itemsTab.slots[targetSlot]:SetSelItemId(item.id)
		if params.active ~= nil then
			build.itemsTab.slots[targetSlot].active = (params.active == true)
		end
		ctx.finalizeSlotMutation(entry)
		return {
			ok = true,
			slot = slotName,
			rev = entry.rev,
			equippedSlot = targetSlot,
			itemId = item.id,
			itemName = item.name,
			baseName = item.baseName,
			rarity = item.rarity,
			stats = ctx.extractStatsTable(),
		}
	end

	methods.unequip_item = function(params)
		if not params or not params.targetSlot then
			error("params.targetSlot is required", 0)
		end
		local slotName = ctx.normalizeSlotName(params, "slot")
		local entry = ctx.ensureSlot(slotName, false)
		local ctrl = ctx.build.itemsTab.slots[params.targetSlot]
		if not ctrl then
			error("Unknown equipment slot '" .. tostring(params.targetSlot) .. "'", 0)
		end
		ctx.pushUndoSnapshot(entry)
		ctrl:SetSelItemId(0)
		ctx.finalizeSlotMutation(entry)
		return {
			ok = true,
			slot = slotName,
			rev = entry.rev,
			unequippedSlot = params.targetSlot,
			stats = ctx.extractStatsTable(),
		}
	end

	ctx.restoreChakraRunes = restoreChakraRunes
	ctx.normalizeCharacterRunes = normalizeCharacterRunes
	ctx.parsePlannerEquipment = parsePlannerEquipment
	ctx.loadPlannerBuild = loadPlannerBuild
end
