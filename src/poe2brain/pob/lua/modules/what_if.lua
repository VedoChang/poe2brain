-- SPDX-License-Identifier: GPL-3.0-only
-- Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
-- modules/what_if.lua
-- Transactional multi-slot build state management for what-if sandboxing,
-- cross-slot comparison, snapshotting/restore, and undo/redo history.

return function(ctx)
	local dkjson = ctx.dkjson
	local methods = ctx.methods

	methods.slot_sync_tag = function(params)
		local s = ctx.normalizeSlotName(params, "slot")
		local entry = ctx.slots[s]
		if entry and params and params.setTag then
			entry.syncTag = tostring(params.setTag)
		end
		return {
			exists = entry ~= nil,
			syncTag = (entry and entry.syncTag) or dkjson.null,
		}
	end

	methods.list_slots = function()
		local slots = ctx.slots
		if ctx.activeSlot and slots[ctx.activeSlot] then
			ctx.setSlotXml(slots[ctx.activeSlot], ctx.saveEngineToXML(), slots[ctx.activeSlot].syncTag)
		end
		local out = {}
		for name, entry in pairs(slots) do
			out[#out + 1] = {
				slot = name,
				rev = entry.rev or 1,
				isActive = (name == ctx.activeSlot),
				undoDepth = #(entry.undoStack or {}),
				redoDepth = #(entry.redoStack or {}),
				xmlBytes = ctx.packedXmlBytes(entry.packed),
			}
		end
		table.sort(out, function(a, b) return a.slot < b.slot end)
		return { activeSlot = ctx.activeSlot, slots = out }
	end

	methods.snapshot_all_slots = function()
		local slots = ctx.slots
		if ctx.activeSlot and slots[ctx.activeSlot] then
			ctx.setSlotXml(slots[ctx.activeSlot], ctx.saveEngineToXML())
		end
		local snapSlots = {}
		for name, entry in pairs(slots) do
			local undoXmls = {}
			for i, u in ipairs(entry.undoStack or {}) do
				undoXmls[i] = ctx.unpackXml(u)
			end
			local redoXmls = {}
			for i, r in ipairs(entry.redoStack or {}) do
				redoXmls[i] = ctx.unpackXml(r)
			end
			snapSlots[name] = {
				xml = ctx.getSlotXml(entry),
				rev = entry.rev or 1,
				undoStack = undoXmls,
				redoStack = redoXmls,
			}
		end
		return {
			activeSlot = ctx.activeSlot,
			slots = ctx.jsonObj(snapSlots),
		}
	end

	methods.restore_all_slots = function(params)
		if not params or type(params.slots) ~= "table" then
			error("params.slots (map of slot -> {xml, rev}) is required", 0)
		end
		local newSlots = {}
		for name, rawEntry in pairs(params.slots) do
			local sName = tostring(name)
			if type(rawEntry) == "table" and type(rawEntry.xml) == "string" and rawEntry.xml ~= "" then
				local undoPacked = {}
				if type(rawEntry.undoStack) == "table" then
					local startIdx = math.max(1, #rawEntry.undoStack - ctx.MAX_HISTORY + 1)
					for i = startIdx, #rawEntry.undoStack do
						undoPacked[#undoPacked + 1] = ctx.packXml(rawEntry.undoStack[i])
					end
				end
				local redoPacked = {}
				if type(rawEntry.redoStack) == "table" then
					local startIdx = math.max(1, #rawEntry.redoStack - ctx.MAX_HISTORY + 1)
					for i = startIdx, #rawEntry.redoStack do
						redoPacked[#redoPacked + 1] = ctx.packXml(rawEntry.redoStack[i])
					end
				end
				newSlots[sName] = {
					name = sName,
					packed = ctx.packXml(rawEntry.xml),
					rev = tonumber(rawEntry.rev) or 1,
					undoStack = undoPacked,
					redoStack = redoPacked,
				}
			end
		end
		if not newSlots["main"] then
			ctx.resetEngineToNewBuild("main")
			newSlots["main"] = {
				name = "main",
				packed = ctx.packXml(ctx.saveEngineToXML()),
				rev = 1,
				undoStack = {},
				redoStack = {},
			}
		end
		ctx.slots = newSlots
		local targetActive = (params.activeSlot and newSlots[tostring(params.activeSlot)]) and tostring(params.activeSlot) or "main"
		ctx.activeSlot = targetActive
		local activeXml = ctx.getSlotXml(newSlots[ctx.activeSlot])
		ctx.loadEngineFromXML(activeXml, ctx.activeSlot)
		activeXml = nil
		collectgarbage("collect")
		return { ok = true, activeSlot = ctx.activeSlot }
	end

	methods.switch_slot = function(params)
		if not params or not params.slot then
			error("params.slot is required", 0)
		end
		local slotName = ctx.normalizeSlotName(params, "slot")
		local entry = ctx.ensureSlot(slotName, params.createIfMissing ~= false)
		return {
			slot = slotName,
			rev = entry.rev,
			character = ctx.extractCharacterInfo(),
			stats = ctx.extractStatsTable(),
		}
	end

	methods.clone_slot = function(params)
		if not params or not params.target then
			error("params.target is required", 0)
		end
		local slots = ctx.slots
		local srcName = ctx.normalizeSlotName(params, "source")
		local dstName = ctx.normalizeSlotName(params, "target")
		if not slots[srcName] then
			error("Source slot '" .. srcName .. "' does not exist", 0)
		end
		if srcName == ctx.activeSlot then
			ctx.setSlotXml(slots[srcName], ctx.saveEngineToXML())
		end
		slots[dstName] = {
			name = dstName,
			packed = slots[srcName].packed,
			rev = 1,
			undoStack = {},
			redoStack = {},
		}
		if dstName == ctx.activeSlot and srcName ~= dstName then
			local dstXml = ctx.getSlotXml(slots[dstName])
			ctx.loadEngineFromXML(dstXml, dstName)
			dstXml = nil
		elseif params.activate then
			if srcName == ctx.activeSlot then
				ctx.activeSlot = dstName
				if ctx.build then ctx.build.buildName = dstName end
			else
				ctx.ensureSlot(dstName, false)
			end
		end
		return {
			ok = true,
			source = srcName,
			target = dstName,
			activeSlot = ctx.activeSlot,
			xmlBytes = ctx.packedXmlBytes(slots[dstName].packed),
		}
	end

	methods.reset_slot = function(params)
		local slots = ctx.slots
		local slotName = ctx.normalizeSlotName(params, "slot")
		if ctx.activeSlot ~= slotName and slots[ctx.activeSlot] then
			ctx.setSlotXml(slots[ctx.activeSlot], ctx.saveEngineToXML())
		end
		local prevEntry = slots[slotName]
		local undoStack = prevEntry and prevEntry.undoStack or {}
		if prevEntry and prevEntry.packed then
			local curPacked = (ctx.activeSlot == slotName) and ctx.packXml(ctx.saveEngineToXML()) or prevEntry.packed
			table.insert(undoStack, curPacked)
			if #undoStack > ctx.MAX_HISTORY then table.remove(undoStack, 1) end
		end
		ctx.resetEngineToNewBuild((params and params.name) or slotName)
		ctx.activeSlot = slotName
		ctx.applyCharacterOptions(params)
		ctx.refreshBuild()
		slots[slotName] = {
			name = slotName,
			packed = ctx.packXml(ctx.saveEngineToXML()),
			rev = (prevEntry and (prevEntry.rev + 1)) or 1,
			undoStack = undoStack,
			redoStack = {},
		}
		collectgarbage("collect")
		return {
			slot = slotName,
			rev = slots[slotName].rev,
			character = ctx.extractCharacterInfo(),
			stats = ctx.extractStatsTable(),
		}
	end

	methods.delete_slot = function(params)
		if not params or not params.slot then
			error("params.slot is required", 0)
		end
		local slots = ctx.slots
		local slotName = tostring(params.slot)
		if slotName == "main" then
			error("Cannot delete primary 'main' slot; use reset_slot instead", 0)
		end
		if not slots[slotName] then
			error("Unknown slot '" .. slotName .. "'", 0)
		end
		slots[slotName] = nil
		if ctx.activeSlot == slotName then
			local mainXml = ctx.getSlotXml(slots["main"])
			ctx.loadEngineFromXML(mainXml, "main")
			mainXml = nil
			ctx.activeSlot = "main"
		end
		collectgarbage("collect")
		return { ok = true, deleted = slotName, activeSlot = ctx.activeSlot }
	end

	methods.undo = function(params)
		local slotName = ctx.normalizeSlotName(params, "slot")
		local entry = ctx.ensureSlot(slotName, false)
		if #entry.undoStack == 0 then
			error("Nothing to undo in slot '" .. slotName .. "'", 0)
		end
		table.insert(entry.redoStack, ctx.packXml(ctx.saveEngineToXML()))
		if #entry.redoStack > ctx.MAX_HISTORY then
			table.remove(entry.redoStack, 1)
		end
		local prevPacked = table.remove(entry.undoStack)
		local prevXml = ctx.unpackXml(prevPacked)
		ctx.loadEngineFromXML(prevXml, slotName)
		prevXml = nil
		entry.packed = prevPacked
		entry.rev = entry.rev + 1
		collectgarbage("collect")
		return {
			slot = slotName,
			rev = entry.rev,
			undoDepth = #entry.undoStack,
			redoDepth = #entry.redoStack,
			character = ctx.extractCharacterInfo(),
			stats = ctx.extractStatsTable(),
		}
	end

	methods.redo = function(params)
		local slotName = ctx.normalizeSlotName(params, "slot")
		local entry = ctx.ensureSlot(slotName, false)
		if #entry.redoStack == 0 then
			error("Nothing to redo in slot '" .. slotName .. "'", 0)
		end
		table.insert(entry.undoStack, ctx.packXml(ctx.saveEngineToXML()))
		if #entry.undoStack > ctx.MAX_HISTORY then
			table.remove(entry.undoStack, 1)
		end
		local nextPacked = table.remove(entry.redoStack)
		local nextXml = ctx.unpackXml(nextPacked)
		ctx.loadEngineFromXML(nextXml, slotName)
		nextXml = nil
		entry.packed = nextPacked
		entry.rev = entry.rev + 1
		collectgarbage("collect")
		return {
			slot = slotName,
			rev = entry.rev,
			undoDepth = #entry.undoStack,
			redoDepth = #entry.redoStack,
			character = ctx.extractCharacterInfo(),
			stats = ctx.extractStatsTable(),
		}
	end

	methods.set_level = function(params)
		if not params or params.level == nil then
			error("params.level (1..100) is required", 0)
		end
		local lvl = tonumber(params.level)
		if not lvl or lvl < 1 or lvl > 100 or math.floor(lvl) ~= lvl then
			error("Invalid character level (must be integer 1..100)", 0)
		end
		lvl = math.floor(lvl)
		local slotName = ctx.normalizeSlotName(params, "slot")
		local entry = ctx.ensureSlot(slotName, false)
		local build = ctx.build
		local prevLvl = math.floor(tonumber(build.characterLevel) or 1)
		if prevLvl == lvl then
			return {
				ok = true,
				changed = false,
				slot = slotName,
				rev = entry.rev,
				levelBefore = prevLvl,
				levelAfter = lvl,
				character = ctx.extractCharacterInfo(),
				stats = ctx.extractStatsTable(),
			}
		end
		ctx.pushUndoSnapshot(entry)
		build.characterLevel = lvl
		build.characterLevelAutoMode = false
		if build.controls and build.controls.characterLevel and build.controls.characterLevel.SetText then
			build.controls.characterLevel:SetText(tostring(lvl))
		end
		if build.configTab and build.configTab.BuildModList then
			build.configTab:BuildModList()
		end
		ctx.finalizeSlotMutation(entry)
		return {
			ok = true,
			changed = true,
			slot = slotName,
			rev = entry.rev,
			levelBefore = prevLvl,
			levelAfter = lvl,
			character = ctx.extractCharacterInfo(),
			stats = ctx.extractStatsTable(),
		}
	end

	methods.validate_config_keys = function(params)
		local keys = (params and type(params.keys) == "table") and params.keys or {}
		local meta = ctx.configMetaByVar or {}
		local known = {}
		local unknown = {}
		for _, rawKey in ipairs(keys) do
			local k = tostring(rawKey)
			if k == "customMods" or k:sub(1, 5) == "quest" or meta[k] ~= nil then
				known[#known + 1] = k
			else
				unknown[#unknown + 1] = k
			end
		end
		return {
			known = known,
			unknown = unknown,
		}
	end

	methods.get_weapon_set_cap = function(params)
		local slotName = ctx.normalizeSlotName(params, "slot")
		ctx.ensureSlot(slotName, false)
		local build = ctx.build
		local baseMax = tonumber(build and build.maxWeaponSets) or 24
		local mainOut = build and build.calcsTab and build.calcsTab.mainOutput
		if not mainOut and build and build.calcsTab and build.calcsTab.mainEnv and build.calcsTab.mainEnv.player then
			mainOut = build.calcsTab.mainEnv.player.output
		end
		local extra = math.floor(ctx.safeNum(mainOut and mainOut.PassivePointsToWeaponSetPoints, 0))
		return {
			slot = slotName,
			baseMaxWeaponSetPoints = baseMax,
			extraWeaponSetPoints = extra,
			maxWeaponSetPoints = baseMax + extra,
		}
	end

	methods.set_socket_group_states = function(params)
		if not params or type(params.states) ~= "table" then
			error("params.states (array of {groupIndex, enabled}) is required", 0)
		end
		local slotName = ctx.normalizeSlotName(params, "slot")
		local entry = ctx.ensureSlot(slotName, false)
		local build = ctx.build
		local groups = (build and build.skillsTab and build.skillsTab.socketGroupList) or {}
		local changed = {}
		local anyChanged = false
		for _, st in ipairs(params.states) do
			if type(st) == "table" and st.groupIndex ~= nil then
				local idx = math.floor(tonumber(st.groupIndex) or 0)
				local grp = groups[idx]
				if grp then
					local wantEnabled = (st.enabled == true)
					local curEnabled = (grp.enabled ~= false)
					if curEnabled ~= wantEnabled then
						if not anyChanged then
							ctx.pushUndoSnapshot(entry)
							anyChanged = true
						end
						grp.enabled = wantEnabled
						changed[#changed + 1] = {
							groupIndex = idx,
							enabled = wantEnabled,
							label = tostring(st.skillName or grp.label or ("Group #" .. tostring(idx))),
						}
					end
				end
			end
		end
		if anyChanged then
			ctx.finalizeSlotMutation(entry)
		end
		return {
			ok = true,
			slot = slotName,
			rev = entry.rev,
			changedCount = #changed,
			changed = changed,
			stats = ctx.extractStatsTable(),
		}
	end

	methods.mutate_tree = function(params)
		local slotName = ctx.normalizeSlotName(params, "slot")
		local res = nil
		if params and type(params.removeNodeIds) == "table" and #params.removeNodeIds > 0 then
			res = methods.dealloc_nodes({ slot = slotName, nodeIds = params.removeNodeIds })
		end
		if params and type(params.addNodeIds) == "table" and #params.addNodeIds > 0 then
			res = methods.alloc_nodes({
				slot = slotName,
				nodeIds = params.addNodeIds,
				connectPath = params.connectPath ~= false,
			})
		end
		if res ~= nil then
			return res
		end
		local entry = ctx.ensureSlot(slotName, false)
		return {
			ok = true,
			slot = slotName,
			rev = entry.rev,
			stats = ctx.extractStatsTable(),
		}
	end

	-- Fast single-pass read-only CALCULATOR evaluation with clean CALCULATOR cache isolation.
	local function evalFastCalculatorStats()
		if GlobalCache and GlobalCache.cachedData and GlobalCache.cachedData.CALCULATOR then
			wipeTable(GlobalCache.cachedData.CALCULATOR)
		end
		return ctx.evalCalculatorBuildStats()
	end

	local function itemNeedsMainModeFallback(item)
		if not item then
			return false
		end
		if type(item.grantedSkills) == "table" and #item.grantedSkills > 0 then
			return true
		end
		if item.clusterJewel then
			return true
		end
		if item.baseName == "Timeless Jewel" or (item.base and item.base.subType == "Timeless") then
			return true
		end
		if type(item.jewelData) == "table" and item.jewelData.conqueredBy then
			return true
		end
		return false
	end

	local function weaponSwapChangesOffhandCompat(build, targetSlot, oldItem, newItem)
		if not targetSlot or not targetSlot:match("^Weapon 1") then
			return false
		end
		local offSlotName = (targetSlot == "Weapon 1 Swap") and "Weapon 2 Swap" or "Weapon 2"
		local offCtrl = build.itemsTab and build.itemsTab.slots and build.itemsTab.slots[offSlotName]
		if not offCtrl or (offCtrl.selItemId or 0) == 0 then
			return false
		end
		if oldItem and newItem and oldItem.base and newItem.base and oldItem.base.type == newItem.base.type then
			return false
		end
		-- Unequipping Weapon 1 (newItem == nil) or switching weapon base type while offhand is equipped:
		-- check if newItem is nil (unequipping does not auto-unequip offhand in PoB2) vs equipping a different weapon type.
		if newItem == nil then
			return false
		end
		local wInfo = newItem.base and ctx.data and ctx.data.weaponTypeInfo and ctx.data.weaponTypeInfo[newItem.base.type]
		local isOneHand = wInfo and wInfo.oneHand
		if not isOneHand then
			return true
		end
		return false
	end

	local function normalizeItemRawForDiff(rawStr)
		if type(rawStr) ~= "string" then
			return nil
		end
		local cleaned = rawStr:gsub("Unique ID:%s*[0-9a-fA-F]+", "Unique ID: <id>")
		return cleaned:match("^%s*(.-)%s*$")
	end

	local function captureFastCowState(build, opts)
		local snap = {
			touchConfig = opts.touchConfig == true,
			touchLevel = opts.touchLevel == true,
			touchTree = opts.touchTree == true,
			touchItems = opts.touchItems == true,
			touchJewels = opts.touchJewels == true,
			tempItemIds = {},
			slotSnapshots = {},
			socketGroupEnabled = {},
		}
		if snap.touchConfig or snap.touchLevel then
			local ct = build.configTab
			snap.origInput = copyTable(ct.input)
			snap.origPlaceholder = copyTable(ct.placeholder)
			local activeSet = ct.configSets and ct.configSets[ct.activeConfigSetId]
			snap.origCustomModsList = (activeSet and activeSet.customModsList)
				and copyTable(activeSet.customModsList)
				or nil
		end
		if snap.touchLevel then
			snap.origLevel = build.characterLevel
			snap.origAutoMode = build.characterLevelAutoMode
			snap.origSourceGems = {}
			for _, grp in ipairs((build.skillsTab and build.skillsTab.socketGroupList) or {}) do
				local g = grp.gemList and grp.gemList[1]
				if g and g.fromItem then
					snap.origSourceGems[#snap.origSourceGems + 1] = {
						gem = g,
						level = g.level,
						reqLevel = g.reqLevel,
						reqStr = g.reqStr,
						reqDex = g.reqDex,
						reqInt = g.reqInt,
					}
				end
			end
		end
		if snap.touchTree or snap.touchJewels then
			local spec = build.spec
			snap.origFinalModLists = {}
			snap.origGrantedSkills = {}
			for nid, node in pairs((spec and spec.nodes) or {}) do
				if type(nid) == "number" then
					if node.finalModList ~= node.modList then
						snap.origFinalModLists[nid] = node.finalModList
					end
					if node.grantedSkills ~= nil then
						snap.origGrantedSkills[nid] = copyTable(node.grantedSkills)
					end
				end
			end
		end
		if snap.touchTree then
			local spec = build.spec
			snap.origAllocNodes = {}
			for nid, node in pairs((spec and spec.allocNodes) or {}) do
				snap.origAllocNodes[nid] = {
					node = node,
					allocMode = node.allocMode,
				}
			end
			snap.origHashOverrides = {}
			for nid, ov in pairs((spec and spec.hashOverrides) or {}) do
				snap.origHashOverrides[nid] = ov
			end
			snap.origMasterySelections = {}
			for nid, ms in pairs((spec and spec.masterySelections) or {}) do
				snap.origMasterySelections[nid] = ms
			end
		end
		if snap.touchItems and type(opts.itemSlots) == "table" then
			for _, sName in ipairs(opts.itemSlots) do
				local ctrl = build.itemsTab and build.itemsTab.slots and build.itemsTab.slots[sName]
				if ctrl and not snap.slotSnapshots[sName] then
					local setEntry = build.itemsTab.activeItemSet and build.itemsTab.activeItemSet[sName]
					snap.slotSnapshots[sName] = {
						ctrl = ctrl,
						selItemId = ctrl.selItemId,
						active = ctrl.active,
						setSelItemId = setEntry and setEntry.selItemId or nil,
						hasSetEntry = setEntry ~= nil,
						nodeId = ctrl.nodeId,
						jewelId = (ctrl.nodeId and build.spec and build.spec.jewels) and build.spec.jewels[ctrl.nodeId] or nil,
					}
				end
			end
		end
		return snap
	end

	local function restoreFastCowState(build, snap)
		if not snap then
			return
		end
		-- 1. Restore socketGroup enabled overrides if any
		for grp, origEnabled in pairs(snap.socketGroupEnabled or {}) do
			grp.enabled = origEnabled
		end
		snap.socketGroupEnabled = {}
		-- 2. Restore equipment slots and purge temporary Item objects
		if snap.touchItems then
			for sName, sSnap in pairs(snap.slotSnapshots or {}) do
				sSnap.ctrl.selItemId = sSnap.selItemId
				sSnap.ctrl.active = sSnap.active
				if sSnap.nodeId then
					if build.spec and build.spec.jewels then
						build.spec.jewels[sSnap.nodeId] = sSnap.jewelId
					end
				elseif sSnap.hasSetEntry and build.itemsTab.activeItemSet and build.itemsTab.activeItemSet[sName] then
					build.itemsTab.activeItemSet[sName].selItemId = sSnap.setSelItemId
				end
			end
			for _, tmpId in ipairs(snap.tempItemIds or {}) do
				build.itemsTab.items[tmpId] = nil
			end
			snap.tempItemIds = {}
		end
		-- 3. Restore passive tree allocations & cached node mod lists
		if snap.touchTree and build.spec then
			local spec = build.spec
			for nid, node in pairs(spec.allocNodes or {}) do
				if not snap.origAllocNodes[nid] then
					node.alloc = false
					node.allocMode = 0
					spec.allocNodes[nid] = nil
				end
			end
			for nid, info in pairs(snap.origAllocNodes or {}) do
				local node = info.node
				node.alloc = true
				node.allocMode = info.allocMode
				spec.allocNodes[nid] = node
			end
			if spec.hashOverrides then
				wipeTable(spec.hashOverrides)
				for nid, ov in pairs(snap.origHashOverrides or {}) do
					spec.hashOverrides[nid] = ov
				end
			end
			if spec.masterySelections then
				wipeTable(spec.masterySelections)
				for nid, ms in pairs(snap.origMasterySelections or {}) do
					spec.masterySelections[nid] = ms
				end
			end
			spec:BuildAllDependsAndPaths()
		end
		if (snap.touchTree or snap.touchJewels) and build.spec then
			for nid, node in pairs(build.spec.nodes or {}) do
				if type(nid) == "number" then
					local origFml = snap.origFinalModLists and snap.origFinalModLists[nid]
					if origFml ~= nil then
						node.finalModList = origFml
					else
						node.finalModList = node.modList
					end
					local origGs = snap.origGrantedSkills and snap.origGrantedSkills[nid]
					if origGs ~= nil then
						node.grantedSkills = copyTable(origGs)
					else
						node.grantedSkills = nil
					end
				end
			end
		end
		-- 4. Restore character level & item-granted sourceGem levels
		if snap.touchLevel then
			build.characterLevel = snap.origLevel
			build.characterLevelAutoMode = snap.origAutoMode
			for _, gs in ipairs(snap.origSourceGems or {}) do
				gs.gem.level = gs.level
				gs.gem.reqLevel = gs.reqLevel
				gs.gem.reqStr = gs.reqStr
				gs.gem.reqDex = gs.reqDex
				gs.gem.reqInt = gs.reqInt
			end
		end
		-- 5. Restore config tables & rebuild config mod list
		if snap.touchConfig or snap.touchLevel then
			local ct = build.configTab
			wipeTable(ct.input)
			for k, v in pairs(snap.origInput or {}) do
				ct.input[k] = v
			end
			wipeTable(ct.placeholder)
			for k, v in pairs(snap.origPlaceholder or {}) do
				ct.placeholder[k] = v
			end
			local activeSet = ct.configSets and ct.configSets[ct.activeConfigSetId]
			if activeSet then
				activeSet.customModsList = snap.origCustomModsList
					and copyTable(snap.origCustomModsList)
					or { { title = "Default", enabled = true, text = "" } }
			end
			ct:BuildModList()
		end
		if GlobalCache and GlobalCache.cachedData and GlobalCache.cachedData.CALCULATOR then
			wipeTable(GlobalCache.cachedData.CALCULATOR)
		end
	end

	local function allocateTempItemId(itemsTable)
		local id = 100000
		while itemsTable[id] ~= nil do
			id = id + 1
		end
		return id
	end

	local function applyTempEquipItem(build, snap, targetSlot, itemObj)
		local ctrl = build.itemsTab.slots[targetSlot]
		if not ctrl then
			error("Unknown equipment slot '" .. tostring(targetSlot) .. "'", 0)
		end
		local tmpId = allocateTempItemId(build.itemsTab.items)
		itemObj.id = tmpId
		build.itemsTab.items[tmpId] = itemObj
		itemObj:BuildModList()
		snap.tempItemIds[#snap.tempItemIds + 1] = tmpId
		if ctrl.nodeId then
			if build.spec and build.spec.jewels then
				build.spec.jewels[ctrl.nodeId] = tmpId
			end
		elseif build.itemsTab.activeItemSet and build.itemsTab.activeItemSet[targetSlot] then
			build.itemsTab.activeItemSet[targetSlot].selItemId = tmpId
		end
		ctrl.selItemId = tmpId
	end

	local function applyTempUnequipSlot(build, targetSlot)
		local ctrl = build.itemsTab.slots[targetSlot]
		if not ctrl then
			error("Unknown equipment slot '" .. tostring(targetSlot) .. "'", 0)
		end
		if ctrl.nodeId then
			if build.spec and build.spec.jewels then
				build.spec.jewels[ctrl.nodeId] = 0
			end
		elseif build.itemsTab.activeItemSet and build.itemsTab.activeItemSet[targetSlot] then
			build.itemsTab.activeItemSet[targetSlot].selItemId = 0
		end
		ctrl.selItemId = 0
	end

	local function applyConfigValuesInPlace(build, cfgValues)
		for k, v in pairs(cfgValues) do
			if k == "customMods" then
				local txt = (v == dkjson.null) and "" or tostring(v)
				ctx.setActiveCustomModsText(txt)
			elseif v == dkjson.null then
				build.configTab.input[k] = nil
			else
				build.configTab.input[k] = v
			end
		end
		build.configTab:BuildModList()
	end

	local function applyNodesInPlace(build, deallocIds, allocIds)
		local spec = build.spec
		if type(deallocIds) == "table" and #deallocIds > 0 then
			for _, rawId in ipairs(deallocIds) do
				local nid = tonumber(rawId)
				local node = nid and spec.nodes[nid]
				if node and node.alloc then
					spec:DeallocNode(node)
				end
			end
		end
		if type(allocIds) == "table" and #allocIds > 0 then
			spec:BuildAllDependsAndPaths()
			for _, rawId in ipairs(allocIds) do
				local nid = tonumber(rawId)
				local node = nid and spec.nodes[nid]
				if not node then
					error("Unknown passive nodeId " .. tostring(rawId), 0)
				end
				if node.path and #node.path > 0 then
					spec:AllocNode(node)
				else
					node.alloc = true
					spec.allocNodes[nid] = node
					spec:BuildAllDependsAndPaths()
				end
			end
		end
	end

	methods.simulate_what_if_fast = function(params)
		params = params or {}
		local slotName = ctx.normalizeSlotName(params, "slot")
		ctx.ensureSlot(slotName, false)
		local build = ctx.build

		local effLevel = nil
		if params.level ~= nil and params.level ~= dkjson.null then
			local lvl = tonumber(params.level)
			if not lvl or lvl < 1 or lvl > 100 or math.floor(lvl) ~= lvl then
				error("Invalid character level (must be integer 1..100)", 0)
			end
			effLevel = math.floor(lvl)
		end

		local setConfig = (type(params.setConfig) == "table") and params.setConfig or nil
		local hasConfig = setConfig ~= nil and next(setConfig) ~= nil
		local allocNodeIds = (type(params.allocNodeIds) == "table" and #params.allocNodeIds > 0) and params.allocNodeIds or nil
		local deallocNodeIds = (type(params.deallocNodeIds) == "table" and #params.deallocNodeIds > 0) and params.deallocNodeIds or nil
		local hasTree = (allocNodeIds ~= nil) or (deallocNodeIds ~= nil)
		local equipItems = (type(params.equipItems) == "table") and params.equipItems or nil
		local editSlot = (type(params.editSlot) == "string" and params.editSlot ~= "") and params.editSlot or nil
		local editItemText = (type(params.editItemText) == "string" and params.editItemText ~= "") and params.editItemText or nil

		-- Parse & validate any candidate items up front (before touching build state)
		local parsedEquips = {}
		local touchedSlots = {}
		local touchedSlotSet = {}
		local touchJewels = false
		local jewelNodeIds = {}

		local function registerParsedEquip(label, kind, explicitSlot, rawText)
			local item = new("Item"):Item(rawText)
			if not item or not item.base then
				error("Unrecognized PoE2 item base or malformed item text", 0)
			end
			local targetSlot = ctx.resolveCompatibleSlot(item, explicitSlot)
			local ctrl = build.itemsTab.slots[targetSlot]
			if ctrl.nodeId and not build.itemsTab:IsItemValidForSlot(item, targetSlot) then
				error("Item '" .. item.baseName .. "' does not fit passive socket '" .. targetSlot .. "'", 0)
			end
			local oldItem = (ctrl.selItemId and ctrl.selItemId ~= 0) and build.itemsTab.items[ctrl.selItemId] or nil
			if itemNeedsMainModeFallback(oldItem) or itemNeedsMainModeFallback(item) or weaponSwapChangesOffhandCompat(build, targetSlot, oldItem, item) then
				return false, "item_requires_main_mode"
			end
			if ctrl.nodeId then
				touchJewels = true
				jewelNodeIds[#jewelNodeIds + 1] = ctrl.nodeId
			end
			if not touchedSlotSet[targetSlot] then
				touchedSlotSet[targetSlot] = true
				touchedSlots[#touchedSlots + 1] = targetSlot
			end
			local oldRawNorm = oldItem and normalizeItemRawForDiff(oldItem:BuildRaw()) or nil
			local newRawNorm = normalizeItemRawForDiff(item:BuildRaw())
			local textChanged = (oldRawNorm ~= newRawNorm)
			parsedEquips[#parsedEquips + 1] = {
				label = label,
				kind = kind,
				targetSlot = targetSlot,
				item = item,
				textChanged = textChanged,
			}
			return true, nil
		end

		if editSlot and editItemText then
			local okReg, reason = registerParsedEquip("edit:" .. editSlot, "edited_item", editSlot, editItemText)
			if not okReg then
				return { fastCoW = false, fallbackRequired = true, reason = reason }
			end
		end
		if equipItems then
			local eqKeys = {}
			for k, _ in pairs(equipItems) do eqKeys[#eqKeys + 1] = tostring(k) end
			table.sort(eqKeys)
			for _, sKey in ipairs(eqKeys) do
				local okReg, reason = registerParsedEquip("equip:" .. sKey, "equipment_slot", sKey, tostring(equipItems[sKey]))
				if not okReg then
					return { fastCoW = false, fallbackRequired = true, reason = reason }
				end
			end
		end

		-- Validate tree nodes up front & check for MAIN-only weapon-flag keystones
		if hasTree then
			for _, rawId in ipairs(allocNodeIds or {}) do
				local nid = tonumber(rawId)
				local node = nid and build.spec.nodes[nid]
				if not node then
					error("Unknown passive nodeId " .. tostring(rawId), 0)
				end
				if node.grantedSkills or node.dn == "Giant's Blood" or node.dn == "Instruments of Power" or node.dn == "Lord of the Wilds" then
					return { fastCoW = false, fallbackRequired = true, reason = "tree_keystone_requires_main_mode" }
				end
			end
			for _, rawId in ipairs(deallocNodeIds or {}) do
				local nid = tonumber(rawId)
				local node = nid and build.spec.nodes[nid]
				if node and (node.grantedSkills or node.dn == "Giant's Blood" or node.dn == "Instruments of Power" or node.dn == "Lord of the Wilds") then
					return { fastCoW = false, fallbackRequired = true, reason = "tree_keystone_requires_main_mode" }
				end
			end
		end

		-- Capture clean baseline (from untouched build.calcsTab.mainEnv)
		local beforeChar = ctx.extractCharacterInfo()
		local beforeStats = ctx.extractStatsTable()
		local beforeSkills = ctx.extractSkillsInfo()
		local beforeTree = ctx.extractTreeInfo()
		local beforeConfig = ctx.extractConfigInfo()
		local beforeItems = ctx.extractItemsInfo(false)

		local warnings = {}
		local noOpReasons = {}
		local allPiecesNoOp = true
		local pieces = {}

		-- 1. Level piece
		local curLvl = math.floor(tonumber(build.characterLevel) or 1)
		if effLevel ~= nil then
			if effLevel == curLvl then
				noOpReasons[#noOpReasons + 1] = "Character level is already " .. tostring(effLevel) .. "."
			else
				allPiecesNoOp = false
			end
			pieces[#pieces + 1] = {
				label = "level:" .. tostring(effLevel),
				kind = "config",
				applyFn = function()
					build.characterLevel = effLevel
					build.characterLevelAutoMode = false
					if build.configTab and build.configTab.BuildModList then
						build.configTab:BuildModList()
					end
				end,
			}
		end

		-- 2. Edit/Equip item pieces
		for _, eq in ipairs(parsedEquips) do
			if eq.kind == "edited_item" and not eq.textChanged then
				noOpReasons[#noOpReasons + 1] = "Item edit on '" .. eq.targetSlot .. "' produced no text change."
			else
				if eq.textChanged or eq.kind == "equipment_slot" then
					allPiecesNoOp = false
				end
			end
			local eqRef = eq
			pieces[#pieces + 1] = {
				label = eqRef.label,
				kind = eqRef.kind,
				applyFn = function(snap)
					applyTempEquipItem(build, snap, eqRef.targetSlot, eqRef.item)
				end,
			}
		end

		-- 3. Tree piece
		if hasTree then
			local allocMap = build.spec.allocNodes or {}
			local hasNewAlloc = false
			for _, rawId in ipairs(allocNodeIds or {}) do
				if not allocMap[tonumber(rawId)] then
					hasNewAlloc = true
					break
				end
			end
			local hasRealDealloc = false
			for _, rawId in ipairs(deallocNodeIds or {}) do
				if allocMap[tonumber(rawId)] then
					hasRealDealloc = true
					break
				end
			end
			if not hasNewAlloc and not hasRealDealloc then
				noOpReasons[#noOpReasons + 1] = "Requested passive node allocation/deallocation matched current tree state."
			else
				allPiecesNoOp = false
			end
			pieces[#pieces + 1] = {
				label = "Passive tree",
				kind = "passive_tree",
				applyFn = function()
					applyNodesInPlace(build, deallocNodeIds, allocNodeIds)
				end,
			}
		end

		-- 4. Config piece (validate keys in-place against ctx.configMetaByVar)
		local unknownCfgKeys = {}
		if hasConfig then
			local meta = ctx.configMetaByVar or {}
			local cfgKeys = {}
			for k, _ in pairs(setConfig) do cfgKeys[#cfgKeys + 1] = tostring(k) end
			table.sort(cfgKeys)
			local unknownSet = {}
			for _, k in ipairs(cfgKeys) do
				if not (k == "customMods" or k:sub(1, 5) == "quest" or meta[k] ~= nil) then
					unknownCfgKeys[#unknownCfgKeys + 1] = k
					unknownSet[k] = true
				end
			end
			if #unknownCfgKeys > 0 then
				warnings[#warnings + 1] = "Unrecognized PoB2 config key(s): " .. table.concat(unknownCfgKeys, ", ") .. "."
			end
			local cfgChangedAny = false
			local unchangedKeys = {}
			local curCustom = ctx.getActiveCustomModsText()
			local curInput = (build.configTab and build.configTab.input) or {}
			for _, k in ipairs(cfgKeys) do
				if not unknownSet[k] then
					local v = setConfig[k]
					if k == "customMods" then
						local reqTxt = (v == dkjson.null or v == nil) and "" or tostring(v)
						if reqTxt ~= curCustom then
							cfgChangedAny = true
						else
							unchangedKeys[#unchangedKeys + 1] = k
						end
					else
						local reqVal = (v == dkjson.null) and nil or v
						if curInput[k] ~= reqVal then
							cfgChangedAny = true
						else
							unchangedKeys[#unchangedKeys + 1] = k
						end
					end
				end
			end
			if not cfgChangedAny then
				if #unknownCfgKeys > 0 then
					noOpReasons[#noOpReasons + 1] = "Unknown PoB2 config key(s) had no effect: " .. table.concat(unknownCfgKeys, ", ") .. "."
				end
				if #unchangedKeys > 0 then
					noOpReasons[#noOpReasons + 1] = "Config key(s) already set to requested value(s): " .. table.concat(unchangedKeys, ", ") .. "."
				end
			else
				allPiecesNoOp = false
			end
			pieces[#pieces + 1] = {
				label = "Configuration",
				kind = "config",
				applyFn = function()
					applyConfigValuesInPlace(build, setConfig)
				end,
			}
		end

		if #pieces == 0 then
			noOpReasons[#noOpReasons + 1] = "No mutations were requested."
		end

		-- Fast short-circuit when every piece is provably a no-op (zero state mutation & zero calc!)
		local hasAnyItemChange = false
		for _, eq in ipairs(parsedEquips) do
			if eq.textChanged then
				hasAnyItemChange = true
				break
			end
		end
		if (#pieces == 0) or (allPiecesNoOp and not hasAnyItemChange) then
			local pieceResults = {}
			for _, pc in ipairs(pieces) do
				pieceResults[#pieceResults + 1] = {
					label = pc.label,
					kind = pc.kind,
					stats = beforeStats,
				}
			end
			return {
				fastCoW = true,
				slot = slotName,
				noOp = true,
				stateChanged = false,
				noOpReasons = noOpReasons,
				warnings = warnings,
				jewelNodeIds = jewelNodeIds,
				beforeCharacter = beforeChar,
				beforeStats = beforeStats,
				afterCharacter = beforeChar,
				afterStats = beforeStats,
				skills = beforeSkills,
				beforeTree = beforeTree,
				afterTree = beforeTree,
				beforeConfig = beforeConfig,
				afterConfig = beforeConfig,
				beforeItems = beforeItems,
				afterItems = beforeItems,
				pieceResults = pieceResults,
			}
		end

		-- Apply all mutations in-place under strict CoW snapshot -> eval -> restore!
		local snap = captureFastCowState(build, {
			touchConfig = hasConfig,
			touchLevel = (effLevel ~= nil),
			touchTree = hasTree,
			touchItems = (#touchedSlots > 0),
			touchJewels = touchJewels,
			itemSlots = touchedSlots,
		})

		local afterChar, afterStats, afterTree, afterConfig, afterItems
		local pieceResults = {}
		local computeAttr = (params.computeAttributions ~= false)

		local okSim, simErr = pcall(function()
			for _, pc in ipairs(pieces) do
				pc.applyFn(snap)
			end
			afterStats = evalFastCalculatorStats()
			afterChar = ctx.extractCharacterInfo()
			afterTree = hasTree and ctx.extractTreeInfo() or beforeTree
			afterConfig = hasConfig and ctx.extractConfigInfo() or beforeConfig
			afterItems = (#touchedSlots > 0) and ctx.extractItemsInfo(false) or beforeItems

			if #pieces == 1 then
				pieceResults[1] = {
					label = pieces[1].label,
					kind = pieces[1].kind,
					stats = afterStats,
				}
			elseif computeAttr and #pieces > 1 then
				for _, pc in ipairs(pieces) do
					restoreFastCowState(build, snap)
					pc.applyFn(snap)
					local pStats = evalFastCalculatorStats()
					pieceResults[#pieceResults + 1] = {
						label = pc.label,
						kind = pc.kind,
						stats = pStats,
					}
				end
			end
		end)

		restoreFastCowState(build, snap)
		if not okSim then
			error(simErr, 0)
		end

		return {
			fastCoW = true,
			slot = slotName,
			noOp = false,
			stateChanged = not allPiecesNoOp or hasAnyItemChange,
			noOpReasons = noOpReasons,
			warnings = warnings,
			jewelNodeIds = jewelNodeIds,
			beforeCharacter = beforeChar,
			beforeStats = beforeStats,
			afterCharacter = afterChar,
			afterStats = afterStats,
			skills = beforeSkills,
			beforeTree = beforeTree,
			afterTree = afterTree,
			beforeConfig = beforeConfig,
			afterConfig = afterConfig,
			beforeItems = beforeItems,
			afterItems = afterItems,
			pieceResults = pieceResults,
		}
	end

	methods.ablate_slots_batch = function(params)
		if not params or type(params.scenarios) ~= "table" then
			error("params.scenarios (array of ablation scenarios) is required", 0)
		end
		local slotName = ctx.normalizeSlotName(params, "slot")
		ctx.ensureSlot(slotName, false)
		local build = ctx.build

		local allItemSlots = {}
		local itemSlotSet = {}
		local touchConfig = false
		local touchTree = false
		local touchJewels = false

		for _, sc in ipairs(params.scenarios) do
			if type(sc) == "table" then
				for _, sName in ipairs(sc.unequipSlots or {}) do
					local sn = tostring(sName)
					if not itemSlotSet[sn] then
						itemSlotSet[sn] = true
						allItemSlots[#allItemSlots + 1] = sn
						local ctrl = build.itemsTab and build.itemsTab.slots and build.itemsTab.slots[sn]
						if ctrl and ctrl.nodeId then
							touchJewels = true
						end
					end
				end
				if type(sc.disableConfigs) == "table" and #sc.disableConfigs > 0 then
					touchConfig = true
				end
				if type(sc.removeNodeIds) == "table" and #sc.removeNodeIds > 0 then
					touchTree = true
				end
			end
		end

		local baseStats = ctx.extractStatsTable()
		local baseChar = ctx.extractCharacterInfo()
		local baseSkills = ctx.extractSkillsInfo()
		local baseTree = ctx.extractTreeInfo()
		local baseConfig = ctx.extractConfigInfo()
		local baseItems = ctx.extractItemsInfo(false)

		local snap = captureFastCowState(build, {
			touchConfig = touchConfig,
			touchLevel = false,
			touchTree = touchTree,
			touchItems = (#allItemSlots > 0),
			touchJewels = touchJewels,
			itemSlots = allItemSlots,
		})

		local results = {}
		local okBatch, batchErr = pcall(function()
			for idx, sc in ipairs(params.scenarios) do
				ctx.checkParentAlive()
				local scId = tostring((type(sc) == "table" and sc.id) or idx)
				local fallbackReason = nil
				local unequipSlots = (type(sc) == "table" and type(sc.unequipSlots) == "table") and sc.unequipSlots or {}
				local disableConfigs = (type(sc) == "table" and type(sc.disableConfigs) == "table") and sc.disableConfigs or {}
				local removeNodeIds = (type(sc) == "table" and type(sc.removeNodeIds) == "table") and sc.removeNodeIds or {}

				-- Check if any unequipped item requires MAIN mode (cluster/timeless jewel or main-skill item grant)
				local grantedGroupsToDisable = {}
				for _, rawSlot in ipairs(unequipSlots) do
					local sn = tostring(rawSlot)
					local ctrl = build.itemsTab and build.itemsTab.slots and build.itemsTab.slots[sn]
					if not ctrl then
						fallbackReason = "unknown_slot:" .. sn
						break
					end
					local curItem = (ctrl.selItemId and ctrl.selItemId ~= 0) and build.itemsTab.items[ctrl.selItemId] or nil
					if curItem then
						if curItem.clusterJewel or curItem.baseName == "Timeless Jewel" or (curItem.base and curItem.base.subType == "Timeless") or (type(curItem.jewelData) == "table" and curItem.jewelData.conqueredBy) then
							fallbackReason = "jewel_requires_main_mode"
							break
						end
						if type(curItem.grantedSkills) == "table" and #curItem.grantedSkills > 0 then
							local mainIdx = build.mainSocketGroup or 1
							for gIdx, grp in ipairs((build.skillsTab and build.skillsTab.socketGroupList) or {}) do
								local matchesItem = (grp.sourceItem == curItem) or (grp.slot == sn and type(grp.source) == "string" and grp.source:sub(1, 5) == "Item:")
								if matchesItem then
									if gIdx == mainIdx then
										fallbackReason = "main_skill_item_grant"
										break
									end
									grantedGroupsToDisable[#grantedGroupsToDisable + 1] = grp
								end
							end
							if fallbackReason then break end
						end
					end
				end

				if not fallbackReason and #removeNodeIds > 0 then
					for _, rawId in ipairs(removeNodeIds) do
						local node = build.spec and build.spec.nodes and build.spec.nodes[tonumber(rawId)]
						if node and (node.grantedSkills or node.dn == "Giant's Blood" or node.dn == "Instruments of Power" or node.dn == "Lord of the Wilds") then
							fallbackReason = "tree_keystone_requires_main_mode"
							break
						end
					end
				end

				if fallbackReason then
					results[idx] = {
						id = scId,
						ok = false,
						fallbackRequired = true,
						reason = fallbackReason,
					}
				else
					local okSc, scStatsOrErr = pcall(function()
						for _, rawSlot in ipairs(unequipSlots) do
							applyTempUnequipSlot(build, tostring(rawSlot))
						end
						for _, grp in ipairs(grantedGroupsToDisable) do
							if snap.socketGroupEnabled[grp] == nil then
								snap.socketGroupEnabled[grp] = grp.enabled
							end
							grp.enabled = false
						end
						if #disableConfigs > 0 then
							for _, dc in ipairs(disableConfigs) do
								if dc.isCustomMods then
									ctx.setActiveCustomModsText("")
								elseif dc.resetKey then
									build.configTab.input[tostring(dc.key)] = nil
								else
									build.configTab.input[tostring(dc.key)] = dc.value
								end
							end
							build.configTab:BuildModList()
						end
						if #removeNodeIds > 0 then
							applyNodesInPlace(build, removeNodeIds, nil)
						end
						return evalFastCalculatorStats()
					end)
					restoreFastCowState(build, snap)
					if okSc then
						results[idx] = {
							id = scId,
							ok = true,
							fallbackRequired = false,
							stats = scStatsOrErr,
						}
					else
						results[idx] = {
							id = scId,
							ok = false,
							fallbackRequired = false,
							error = tostring(scStatsOrErr),
						}
					end
				end
			end
		end)

		restoreFastCowState(build, snap)
		if not okBatch then
			error(batchErr, 0)
		end

		return {
			fastCoW = true,
			slot = slotName,
			character = baseChar,
			skills = baseSkills,
			tree = baseTree,
			config = baseConfig,
			items = baseItems,
			baseStats = baseStats,
			results = results,
		}
	end

	local function exportDewateredActiveSlot(slotName)
		return ctx.withDewateredBuild({}, function()
			local dwStats = evalFastCalculatorStats()
			local dwXml = ctx.saveEngineToXML()
			return {
				fastCoW = true,
				slot = slotName,
				xml = dwXml,
				summary = {
					slot = slotName,
					character = ctx.extractCharacterInfo(),
					stats = dwStats,
					skills = ctx.extractSkillsInfo(),
					tree = ctx.extractTreeInfo(),
					items = ctx.extractItemsInfo(false),
					config = ctx.extractConfigInfo(),
				},
			}
		end)
	end

	methods.dewater_export_snapshot = function(params)
		local slotName = ctx.normalizeSlotName(params, "slot")
		ctx.ensureSlot(slotName, false)
		return exportDewateredActiveSlot(slotName)
	end

	-- Dewater two slots in active-first order (1 slot switch instead of 2) and optionally
	-- evaluate the config-only counterfactual in-place in ~50 ms (skipping a full XML reload).
	methods.dewater_export_pair = function(params)
		if not params or not params.slotA or not params.slotB then
			error("params.slotA and params.slotB are required", 0)
		end
		local slotA = ctx.normalizeSlotName(params, "slotA")
		local slotB = ctx.normalizeSlotName(params, "slotB")
		local out = {}
		local order = (ctx.activeSlot == slotB and slotA ~= slotB)
			and { slotB, slotA }
			or { slotA, slotB }
		for _, sName in ipairs(order) do
			ctx.ensureSlot(sName, false)
			out[sName] = exportDewateredActiveSlot(sName)
		end
		-- Now slotA is active if slotB went first, or slotB is active if slotA went first.
		-- If slotA is active, evaluate configB-on-slotA in-place (50ms) so Python avoids an XML load!
		local configSwapSummary = nil
		if params.evalConfigSwap == true and ctx.activeSlot == slotA and out[slotA] and out[slotB] then
			local cfgA = out[slotA].summary.config or {}
			local cfgB = out[slotB].summary.config or {}
			local inpA = cfgA.input or {}
			local inpB = cfgB.input or {}
			local same = (tostring(cfgA.customMods or "") == tostring(cfgB.customMods or ""))
			if same then
				for k, v in pairs(inpA) do
					if inpB[k] ~= v then same = false break end
				end
			end
			if same then
				for k, v in pairs(inpB) do
					if inpA[k] ~= v then same = false break end
				end
			end
			if not same then
				configSwapSummary = ctx.withDewateredBuild({}, function()
					local build = ctx.build
					wipeTable(build.configTab.input)
					for k, v in pairs(inpB) do
						build.configTab.input[k] = v
					end
					ctx.setActiveCustomModsText(tostring(cfgB.customMods or ""))
					build.configTab:BuildModList()
					return {
						stats = evalFastCalculatorStats(),
						character = ctx.extractCharacterInfo(),
						skills = ctx.extractSkillsInfo(),
						tree = ctx.extractTreeInfo(),
						config = ctx.extractConfigInfo(),
						items = ctx.extractItemsInfo(false),
					}
				end)
			end
		end
		return {
			fastCoW = true,
			slotA = out[slotA],
			slotB = out[slotB],
			configSwapSummary = configSwapSummary,
		}
	end

	-- Fast throwaway XML evaluator for compare --attribute counterfactuals:
	-- runs only the MAIN calc pass (skipping GUI CALCS breakdown + hover miscCalculator)
	-- and restores the caller's active slot once at the end.
	methods.eval_xml_snapshots_batch = function(params)
		if not params or type(params.snapshots) ~= "table" then
			error("params.snapshots (array of {id, xml}) is required", 0)
		end
		local restoreSlot = ctx.normalizeSlotName(params, "restoreSlot")
		local restoreEntry = ctx.slots[restoreSlot]
		if not restoreEntry then
			error("Unknown slot '" .. tostring(restoreSlot) .. "'", 0)
		end
		-- Persist outgoing active slot's packed XML without switching to restoreSlot first!
		if ctx.activeSlot and ctx.slots[ctx.activeSlot] then
			local activeEntry = ctx.slots[ctx.activeSlot]
			ctx.setSlotXml(activeEntry, ctx.saveEngineToXML(), activeEntry.syncTag)
		end

		local mainObj = ctx.mainObj
		local results = {}

		local function loadThrowawayXmlMainOnly(xmlText, buildName)
			ctx.teardownActiveBuild()
			mainObj:SetMode("BUILD", false, buildName or "Counterfactual", xmlText)
			local b = mainObj.modes["BUILD"]
			if b and b.calcsTab then
				local ct = b.calcsTab
				ct.BuildOutput = function(self, validateWeaponSets)
					self.powerBuildFlag = true
					for _, node in pairs(self.build.spec.nodes) do
						node.finalModList = node.modList
					end
					self.mainEnv = self.calcs.buildOutput(self.build, "MAIN")
					if self.build.skillsTab:ReconcileSocketGroupWeaponSets(self.mainEnv, validateWeaponSets) then
						wipeGlobalCache()
						self.mainEnv = self.calcs.buildOutput(self.build, "MAIN")
						self.build.skillsTab:CacheSocketGroupWeaponSetValidity(self.mainEnv)
					end
					self.mainOutput = self.mainEnv.player.output
					self.calcsEnv = self.mainEnv
					self.calcsOutput = self.mainOutput
					self.miscCalculator = { function() return self.mainOutput end, self.mainOutput }
				end
			end
			runCallback("OnFrame")
			ctx.closeAllPopups()
			b = mainObj.modes["BUILD"]
			ctx.build = b
			b.viewMode = "NOTES"
			ctx.bindImportedGrantedSkills()
		end

		local okBatch, batchErr = pcall(function()
			for idx, snap in ipairs(params.snapshots) do
				ctx.checkParentAlive()
				local sid = tostring((type(snap) == "table" and snap.id) or idx)
				local xmlText = (type(snap) == "table" and type(snap.xml) == "string") and snap.xml or ""
				if xmlText == "" then
					results[idx] = { id = sid, ok = false, error = "empty xml" }
				else
					local okOne, statsOrErr = pcall(function()
						loadThrowawayXmlMainOnly(xmlText, sid)
						return {
							stats = ctx.extractStatsTable(),
							character = ctx.extractCharacterInfo(),
							skills = ctx.extractSkillsInfo(),
							tree = ctx.extractTreeInfo(),
							config = ctx.extractConfigInfo(),
							items = ctx.extractItemsInfo(false),
						}
					end)
					if okOne then
						results[idx] = {
							id = sid,
							ok = true,
							summary = statsOrErr,
						}
					else
						results[idx] = {
							id = sid,
							ok = false,
							error = tostring(statsOrErr),
						}
					end
				end
			end
		end)

		-- Always restore restoreSlot cleanly with full standard engine state.
		local restoreXml = ctx.getSlotXml(restoreEntry)
		ctx.loadEngineFromXML(restoreXml, restoreSlot)
		ctx.activeSlot = restoreSlot
		collectgarbage("collect")

		if not okBatch then
			error(batchErr, 0)
		end
		return {
			fastCoW = true,
			restoreSlot = restoreSlot,
			results = results,
		}
	end
end
