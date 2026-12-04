-- SPDX-License-Identifier: GPL-3.0-only
-- Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
-- modules/skills_grants.lua
-- Granted-skill binding, Spirit reservation inspection, main skill selection/resolution,
-- and socket group mutation RPCs.

return function(ctx)
	local data = ctx.data
	local dkjson = ctx.dkjson
	local methods = ctx.methods
	local safeNum = ctx.safeNum

	local function bindImportedGrantedSkills()
		local build = ctx.build
		local skills = build.skillsTab
		local groups = skills.socketGroupList
		local grants, claimed, ambiguousNames, ambiguousSeen = {}, {}, {}, {}
		for _, group in ipairs(groups) do
			if (group.sourceItem or group.sourceNode) and #group.gemList == 1 then
				local name = group.gemList[1].nameSpec
				grants[name] = grants[name] or {}
				table.insert(grants[name], group)
			end
		end
		local function recordAmbiguous(name)
			if not ambiguousSeen[name] then
				ambiguousSeen[name] = true
				ambiguousNames[#ambiguousNames + 1] = name
			end
		end
		for _, group in ipairs(groups) do
			local gem = group.gemList[1]
			local effect = gem and data.skills[gem.skillId]
			if not group.source and gem and grants[gem.nameSpec] then
				local explicitSlotMatch = group.slot ~= nil
				if not gem.skillId or explicitSlotMatch or (effect and (effect.fromItem or effect.fromTree)) then
					local matched, isAmbiguous = nil, false
					for _, source in ipairs(grants[gem.nameSpec]) do
						if (not gem.skillId or gem.skillId == source.gemList[1].skillId) and (not group.slot or group.slot == source.slot)
							and ((group.set1 ~= false and source.set1 ~= false) or (group.set2 ~= false and source.set2 ~= false)) then
							if matched then
								isAmbiguous = true
								break
							end
							matched = source
						end
					end
					if matched and not isAmbiguous then
						if not gem.skillId and not explicitSlotMatch then
							for _, entry in pairs(data.gems) do
								if entry.name == gem.nameSpec and not (entry.grantedEffect.fromItem or entry.grantedEffect.fromTree) then
									isAmbiguous = true
									break
								end
							end
						end
						if isAmbiguous or claimed[matched] or #matched.gemList ~= 1 then
							recordAmbiguous(gem.nameSpec)
						else
							claimed[matched] = group
						end
					elseif isAmbiguous then
						recordAmbiguous(gem.nameSpec)
					end
				else
					recordAmbiguous(gem.nameSpec)
				end
			end
		end
		if #ambiguousNames > 0 then
			ctx.setPoe2BrainMeta({ ambiguousGrantedSkills = ambiguousNames })
		end
		if not next(claimed) then return end
		local originals = {}
		for i, group in ipairs(groups) do originals[i] = claimed[group] or group end
		for source, group in pairs(claimed) do
			group.source, group.slot = source.source, source.slot
			group.gemList[1].skillId = source.gemList[1].skillId
			group.gemList[1].level = source.gemList[1].level
			skills:ProcessSocketGroup(group)
		end
		for i = #groups, 1, -1 do
			if claimed[groups[i]] then table.remove(groups, i) end
		end
		local remap = {}
		for i, group in ipairs(originals) do remap[i] = isValueInArray(groups, group) end
		build.mainSocketGroup = remap[build.mainSocketGroup]
		build.calcsTab.input.skill_number = remap[build.calcsTab.input.skill_number]
		skills.displayGroup = claimed[skills.displayGroup] or skills.displayGroup
		ctx.refreshBuild()
		return remap
	end

	local function extractSpiritReservations()
		local build = ctx.build
		local entries = {}
		local env = build and build.calcsTab and build.calcsTab.mainEnv
		local activeByGroup = {}
		if env and env.player and env.player.activeSkillList then
			for _, as in ipairs(env.player.activeSkillList) do
				local st = as.skillTypes or {}
				local sd = as.skillData or {}
				local gel = as.activeEffect and as.activeEffect.grantedEffectLevel or {}
				local baseFlat = safeNum(sd.spiritReservationFlat or gel.spiritReservationFlat, 0)
				local basePct = safeNum(sd.spiritReservationPercent or gel.spiritReservationPercent, 0)
				local reserved = math.floor(safeNum(sd.SpiritReservedBase, 0) + 0.5)
				local hasRes = (SkillType and (st[SkillType.HasReservation] or st[SkillType.Persistent] or st[SkillType.Aura] or st[SkillType.Herald] or st[SkillType.Companion]))
					or sd.SupportedByAutoexertion or baseFlat > 0 or basePct > 0 or reserved > 0
				if hasRes and as.socketGroup then
					local activeInSet = (as.actor == env.player) or (sd.reservesInAllWeaponSets == true)
					local skName = (as.activeEffect and as.activeEffect.grantedEffect and as.activeEffect.grantedEffect.name) or "Unknown"
					if as.activeEffect and as.activeEffect.srcInstance and type(as.activeEffect.srcInstance.nameSpec) == "string" then
						local ns = as.activeEffect.srcInstance.nameSpec
						if ns:match("^Spectre:") or ns:match("^Companion:") then
							skName = ns
						end
					end
					local bucket = activeByGroup[as.socketGroup]
					if not bucket then
						bucket = {}
						activeByGroup[as.socketGroup] = bucket
					end
					bucket[#bucket + 1] = {
						skillName = skName,
						activeInWeaponSet = activeInSet,
						baseFlat = baseFlat,
						basePercent = basePct,
						reserved = activeInSet and reserved or 0,
					}
				end
			end
		end
		for idx, group in ipairs(build.skillsTab.socketGroupList or {}) do
			local wsLabel = build.skillsTab:GetSocketGroupWeaponSetLabel(group)
			if wsLabel ~= "Set 1" and wsLabel ~= "Set 2" then
				wsLabel = "Both"
			end
			local srcItem = (group.sourceItem and group.sourceItem.name) or dkjson.null
			local matched = activeByGroup[group]
			if matched and #matched > 0 then
				for _, m in ipairs(matched) do
					entries[#entries + 1] = {
						groupIndex = idx,
						skillName = m.skillName,
						enabled = group.enabled ~= false,
						weaponSet = wsLabel,
						activeInWeaponSet = m.activeInWeaponSet,
						baseFlat = m.baseFlat,
						basePercent = m.basePercent,
						reserved = m.reserved,
						sourceItemName = srcItem,
					}
				end
			else
				for _, gem in ipairs(group.gemList or {}) do
					local gemData = gem.gemData
					local granted = (gemData and gemData.grantedEffect) or gem.grantedEffect
					if granted and not granted.support then
						local lvl = granted.levels and granted.levels[tonumber(gem.level) or 1] or {}
						local bf = safeNum(lvl.spiritReservationFlat, 0)
						local bp = safeNum(lvl.spiritReservationPercent, 0)
						local st = granted.skillTypes or {}
						local isRes = (SkillType and (st[SkillType.HasReservation] or st[SkillType.Persistent] or st[SkillType.Aura] or st[SkillType.Herald] or st[SkillType.Companion]))
							or bf > 0 or bp > 0
						if isRes then
							entries[#entries + 1] = {
								groupIndex = idx,
								skillName = (gem.nameSpec ~= "" and gem.nameSpec) or granted.name or "Unknown",
								enabled = (group.enabled ~= false) and (gem.enabled ~= false),
								weaponSet = wsLabel,
								activeInWeaponSet = false,
								baseFlat = bf,
								basePercent = bp,
								reserved = 0,
								sourceItemName = srcItem,
							}
						end
					end
				end
			end
		end
		return entries
	end

	local function extractSkillsInfo()
		local build = ctx.build
		local groups = {}
		for idx, group in ipairs(build.skillsTab.socketGroupList or {}) do
			local gems = {}
			for gIdx, gem in ipairs(group.gemList or {}) do
				local gemData = gem.gemData
				local granted = gemData and gemData.grantedEffect or gem.grantedEffect
				gems[#gems + 1] = {
					index = gIdx,
					name = (gemData and gemData.name) or (gem.nameSpec ~= "" and gem.nameSpec) or gem.skillId or "Unknown",
					nameSpec = gem.nameSpec or "",
					gemId = gem.gemId or (gemData and gemData.id) or dkjson.null,
					gameId = (gemData and gemData.gameId) or dkjson.null,
					skillId = gem.skillId or (granted and granted.id) or dkjson.null,
					isSupport = (granted and granted.support) == true,
					level = tonumber(gem.level) or 1,
					quality = tonumber(gem.quality) or 0,
					enabled = gem.enabled ~= false,
				}
			end
			local activeName = dkjson.null
			if group.displaySkillList and group.displaySkillList[group.mainActiveSkill or 1] then
				local ae = group.displaySkillList[group.mainActiveSkill or 1].activeEffect
				if ae and ae.grantedEffect then
					activeName = ae.grantedEffect.name
				end
			end
			local wsLabel = build.skillsTab:GetSocketGroupWeaponSetLabel(group)
			local wsLocked = build.skillsTab:IsSocketGroupWeaponSetLocked(group) == true
			groups[#groups + 1] = {
				index = idx,
				label = group.label or "",
				slot = group.slot or dkjson.null,
				sourceItemName = (group.sourceItem and group.sourceItem.name) or dkjson.null,
				enabled = group.enabled ~= false,
				weaponSet = wsLabel,
				weaponSet1 = group.set1 ~= false,
				weaponSet2 = group.set2 ~= false,
				weaponSetLocked = wsLocked,
				includeInFullDPS = group.includeInFullDPS == true,
				isMainSkill = (build.mainSocketGroup == idx),
				mainActiveSkillIndex = group.mainActiveSkill or 1,
				mainActiveSkillName = activeName,
				gems = gems,
			}
		end
		local meta = build.savers.Poe2Brain or {}
		local filledChakra, emptyChakra = 0, 0
		if build.itemsTab and build.itemsTab.runeSlots and build.itemsTab.runeSlotOrder then
			for _, slotName in ipairs(build.itemsTab.runeSlotOrder) do
				local rslot = build.itemsTab.runeSlots[slotName]
				if rslot and rslot.shown and rslot.shown() then
					local rn = rslot.selRuneName
					if rn and rn ~= "None" and rn ~= "" then
						filledChakra = filledChakra + 1
					else
						emptyChakra = emptyChakra + 1
					end
				end
			end
		end
		return {
			mainSocketGroup = build.mainSocketGroup or 1,
			skillGroupConfirmed = meta.confirmed or false,
			sourceSocketGroup = meta.sourceSocketGroup or build.mainSocketGroup,
			unresolvedEquipment = meta.unresolvedEquipment or {},
			unplacedChakraRunes = meta.unplacedChakraRunes or {},
			filledChakraSlots = filledChakra,
			emptyChakraSlots = emptyChakra,
			ambiguousGrantedSkills = meta.ambiguousGrantedSkills or {},
			itemTabWeaponSet = build.itemsTab.activeItemSet.useSecondWeaponSet and 2 or 1,
			socketGroups = groups,
			spiritReservations = extractSpiritReservations(),
		}
	end

	local function selectImportedSkillGroup(index)
		local build = ctx.build
		local group = build.skillsTab.socketGroupList[index]
		if not group or group.enabled == false or not group.displaySkillList or #group.displaySkillList == 0 then
			error("Choose an enabled skill group from skill_groups (requested " .. tostring(index) .. ")", 0)
		end
		local saved = build.savers.Poe2Brain
		ctx.rememberSourceSkillGroup(saved and saved.sourceSocketGroup or build.mainSocketGroup, true)
		build.mainSocketGroup = index
		ctx.refreshBuild()
		if (ctx.extractStatsTable().EffectiveDPS or 0) <= 0 and #group.displaySkillList > 1 then
			local origMainActive = group.mainActiveSkill or 1
			local bestSub, bestSubDps = origMainActive, 0
			for subIdx = 1, #group.displaySkillList do
				group.mainActiveSkill = subIdx
				group.mainActiveSkillCalcs = subIdx
				ctx.refreshBuild()
				local subDps = safeNum(ctx.extractStatsTable().EffectiveDPS, 0)
				if subDps > bestSubDps then
					bestSubDps = subDps
					bestSub = subIdx
				end
			end
			group.mainActiveSkill = bestSub
			group.mainActiveSkillCalcs = bestSub
			ctx.refreshBuild()
		end
		if ctx.build.calcsTab.mainEnv.mainSocketGroup ~= index then
			error("PoB2 could not calculate the requested skill group " .. tostring(index), 0)
		end
	end

	local function autoResolveMainSocketGroupIfZeroDps()
		local build = ctx.build
		if not build or not build.skillsTab or not build.calcsTab then
			return
		end
		local curStats = ctx.extractStatsTable()
		if (curStats.EffectiveDPS or 0) > 0 then
			return
		end
		local groups = build.skillsTab.socketGroupList or {}
		if #groups <= 1 then
			return
		end
		local okCalc, calcFunc = pcall(function()
			return build.calcsTab:GetMiscCalculator()
		end)
		if not okCalc or type(calcFunc) ~= "function" then
			return
		end
		local bestIdx = nil
		local bestDps = 0
		for idx, grp in ipairs(groups) do
			if grp and grp.enabled ~= false and grp.source ~= "Explode" and type(grp.gemList) == "table" and #grp.gemList > 0 then
				local okRun, candOut = pcall(calcFunc, { mainSocketGroup = idx })
				if okRun and type(candOut) == "table" then
					local st = ctx.extractStatsTable(candOut)
					local d = tonumber(st.EffectiveDPS) or 0
					if d > bestDps then
						bestDps = d
						bestIdx = idx
					end
				end
			end
		end
		if bestIdx and bestIdx ~= build.mainSocketGroup then
			if not (build.savers.Poe2Brain and build.savers.Poe2Brain.sourceSocketGroup) then
				ctx.rememberSourceSkillGroup(build.mainSocketGroup)
			end
			build.mainSocketGroup = bestIdx
			ctx.refreshBuild()
		end
	end

	-- ============================================================================
	-- RPC Methods: Skill Group Mutations
	-- ============================================================================

	methods.paste_socket_group = function(params)
		if not params or type(params.text) ~= "string" or params.text == "" then
			error("params.text (socket group paste text, e.g. 'Spark 20/20  1\\n') is required", 0)
		end
		local slotName = ctx.normalizeSlotName(params, "slot")
		local entry = ctx.ensureSlot(slotName, true)
		local build = ctx.build
		ctx.pushUndoSnapshot(entry)
		build.skillsTab:PasteSocketGroup(params.text)
		local groupIdx = #build.skillsTab.socketGroupList
		local group = build.skillsTab.socketGroupList[groupIdx]
		local unresolvedGems = {}
		if group then
			if params.label then group.label = tostring(params.label) end
			if params.slotName then group.slot = tostring(params.slotName) end
			if params.includeInFullDPS ~= nil then
				group.includeInFullDPS = (params.includeInFullDPS == true)
			elseif groupIdx == 1 then
				group.includeInFullDPS = true
			end
			-- Auto-resolve tiered support names (e.g. "Rapid Casting" -> "Rapid Casting III/II/I")
			local reprocess = false
			for _, gem in ipairs(group.gemList or {}) do
				if not gem.gemData and gem.nameSpec and gem.nameSpec ~= "" then
					local resolved = ctx.findGemDataByIdentifier(gem.nameSpec)
					if resolved then
						gem.gemId = resolved.id
						gem.gemData = resolved
						gem.nameSpec = resolved.name or gem.nameSpec
						reprocess = true
					else
						unresolvedGems[#unresolvedGems + 1] = gem.nameSpec
					end
				end
			end
			if reprocess then
				build.skillsTab:ProcessSocketGroup(group)
			end
		end
		if params.setMain or not build.mainSocketGroup or build.mainSocketGroup == 0 then
			build.mainSocketGroup = groupIdx
			build.savers.Poe2Brain = nil
		end
		ctx.finalizeSlotMutation(entry)
		return {
			ok = true,
			slot = slotName,
			rev = entry.rev,
			groupIndex = groupIdx,
			unresolvedGems = unresolvedGems,
			skills = extractSkillsInfo(),
			stats = ctx.extractStatsTable(),
		}
	end

	methods.copy_main_skill_from_slot = function(params)
		if not params or not params.source then
			error("params.source is required", 0)
		end
		local srcName = ctx.normalizeSlotName(params, "source")
		local dstName = ctx.normalizeSlotName(params, "target")
		ctx.ensureSlot(srcName, false)
		local build = ctx.build
		local srcIdx = tonumber(build.mainSocketGroup) or 1
		local saved = {}
		build.skillsTab:Save(saved)
		local srcGroup
		for _, skillSet in ipairs(saved) do
			if tonumber(skillSet.attrib.id) == build.skillsTab.activeSkillSetId then
				srcGroup = skillSet[srcIdx]
				break
			end
		end
		if not srcGroup or srcGroup.attrib.removed or #srcGroup == 0 then
			error("Source slot '" .. srcName .. "' has no main socket group gems", 0)
		end

		local dstEntry = ctx.ensureSlot(dstName, true)
		build = ctx.build
		ctx.pushUndoSnapshot(dstEntry)
		local skills = build.skillsTab
		local groups = skills.socketGroupList
		local dstIdx = tonumber(build.mainSocketGroup) or 1
		if not groups[dstIdx] then dstIdx = 1 end
		skills:LoadSkill(srcGroup, skills.activeSkillSetId)
		local graft = table.remove(groups)
		groups[dstIdx] = graft
		build.mainSocketGroup = dstIdx
		build.savers.Poe2Brain = nil
		ctx.finalizeSlotMutation(dstEntry)
		return {
			ok = true,
			source = srcName,
			target = dstName,
			groupIndex = dstIdx,
			stats = ctx.extractStatsTable(),
		}
	end

	ctx.bindImportedGrantedSkills = bindImportedGrantedSkills
	ctx.extractSpiritReservations = extractSpiritReservations
	ctx.extractSkillsInfo = extractSkillsInfo
	ctx.selectImportedSkillGroup = selectImportedSkillGroup
	ctx.autoResolveMainSocketGroupIfZeroDps = autoResolveMainSocketGroupIfZeroDps
end
