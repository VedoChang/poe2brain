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
end
