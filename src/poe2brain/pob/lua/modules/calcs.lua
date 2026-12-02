-- SPDX-License-Identifier: GPL-3.0-only
-- Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
-- modules/calcs.lua
-- Calculation breakdown (`calc_breakdown` / `explain_calc`) and modifier provenance inspection.

return function(ctx)
	local dkjson = ctx.dkjson
	local methods = ctx.methods
	local safeNum = ctx.safeNum
	local stripPobColorCodes = ctx.stripPobColorCodes
	local checkParentAlive = ctx.checkParentAlive

	local STAT_QUERY_ALIASES = {
		manacost = {
			outputs = { "ManaCost", "ManaPerSecondCost", "ManaHasCost" },
			breakdowns = { "ManaCost", "ManaPerSecondCost" },
			mods = { "ManaCost", "Cost", "ManaCostNoMult" },
		},
		cost = {
			outputs = { "ManaCost", "ManaPerSecondCost", "LifeCost" },
			breakdowns = { "ManaCost", "ManaPerSecondCost" },
			mods = { "ManaCost", "Cost" },
		},
		castspeed = {
			outputs = { "Speed", "CastRate", "Time" },
			breakdowns = { "Speed" },
			mods = { "Speed" },
			cfg = "skill",
		},
		attackspeed = {
			outputs = { "Speed", "HitSpeed", "Time" },
			breakdowns = { "Speed" },
			mods = { "Speed" },
			cfg = "skill",
		},
		speed = {
			outputs = { "Speed", "MovementSpeedMod", "EffectiveMovementSpeedMod" },
			breakdowns = { "Speed", "MovementSpeedMod" },
			mods = { "Speed", "MovementSpeed" },
			cfg = "skill",
		},
		crit = {
			outputs = { "CritChance", "PreEffectiveCritChance", "CritMultiplier", "CritEffect" },
			breakdowns = { "CritChance", "CritMultiplier", "CritEffect" },
			mods = { "CritChance", "CritMultiplier" },
			cfg = "skill",
		},
		critchance = {
			outputs = { "CritChance", "PreEffectiveCritChance" },
			breakdowns = { "CritChance" },
			mods = { "CritChance" },
			cfg = "skill",
		},
		critmulti = {
			outputs = { "CritMultiplier", "CritEffect" },
			breakdowns = { "CritMultiplier", "CritEffect" },
			mods = { "CritMultiplier" },
			cfg = "skill",
		},
		dps = {
			outputs = { "FullDPS", "CombinedDPS", "TotalDPS", "TotalDot", "AverageDamage", "Speed", "HitChance" },
			breakdowns = { "FullDPS", "CombinedDPS", "TotalDPS", "AverageDamage", "Speed" },
			mods = { "Damage", "SpellDamage", "PhysicalDamage", "LightningDamage", "ColdDamage", "FireDamage", "ChaosDamage" },
			cfg = "skill",
		},
		fulldps = {
			outputs = { "FullDPS", "CombinedDPS", "TotalDPS", "AverageDamage", "Speed" },
			breakdowns = { "FullDPS", "CombinedDPS", "TotalDPS", "AverageDamage" },
			mods = { "Damage", "SpellDamage", "PhysicalDamage", "LightningDamage", "ColdDamage", "FireDamage", "ChaosDamage" },
			cfg = "skill",
		},
		spirit = {
			outputs = { "Spirit", "SpiritReserved", "SpiritUnreserved", "SpiritReservedPercent" },
			breakdowns = { "Spirit", "SpiritReserved" },
			mods = { "Spirit", "SpiritReservationEfficiency", "ReservationEfficiency" },
		},
		es = {
			outputs = { "EnergyShield", "EnergyShieldRecharge", "EnergyShieldRecoveryCap" },
			breakdowns = { "EnergyShield", "EnergyShieldRecharge" },
			mods = { "EnergyShield", "EnergyShieldRecharge", "EnergyShieldRechargeFaster", "Defences" },
		},
		energyshield = {
			outputs = { "EnergyShield", "EnergyShieldRecharge", "EnergyShieldRecoveryCap" },
			breakdowns = { "EnergyShield", "EnergyShieldRecharge" },
			mods = { "EnergyShield", "EnergyShieldRecharge", "Defences" },
		},
		life = {
			outputs = { "Life", "LifeUnreserved", "LifeRegenRecovery" },
			breakdowns = { "Life", "LifeRegenRecovery" },
			mods = { "Life", "LifeRegen", "LifeRegenPercent" },
		},
		mana = {
			outputs = { "Mana", "ManaUnreserved", "ManaRegenRecovery", "ManaCost", "ManaPerSecondCost" },
			breakdowns = { "Mana", "ManaRegenRecovery", "ManaCost" },
			mods = { "Mana", "ManaRegen", "ManaCost" },
		},
		chaosresist = {
			outputs = { "ChaosResist", "ChaosResistOverCap", "ChaosMaximumHitTaken" },
			breakdowns = { "ChaosResist", "ChaosMaximumHitTaken" },
			mods = { "ChaosResist", "ChaosResistMax", "ChaosDamageTaken", "DamageTaken" },
		},
		fireresist = {
			outputs = { "FireResist", "FireResistOverCap", "FireMaximumHitTaken" },
			breakdowns = { "FireResist", "FireMaximumHitTaken" },
			mods = { "FireResist", "ElementalResist", "FireResistMax" },
		},
		coldresist = {
			outputs = { "ColdResist", "ColdResistOverCap", "ColdMaximumHitTaken" },
			breakdowns = { "ColdResist", "ColdMaximumHitTaken" },
			mods = { "ColdResist", "ElementalResist", "ColdResistMax" },
		},
		lightningresist = {
			outputs = { "LightningResist", "LightningResistOverCap", "LightningMaximumHitTaken" },
			breakdowns = { "LightningResist", "LightningMaximumHitTaken" },
			mods = { "LightningResist", "ElementalResist", "LightningResistMax" },
		},
		armour = {
			outputs = { "Armour", "PhysicalDamageReduction", "PhysicalMaximumHitTaken" },
			breakdowns = { "Armour", "PhysicalDamageReduction", "PhysicalMaximumHitTaken" },
			mods = { "Armour", "Defences", "PhysicalDamageReduction", "PhysicalDamageTaken" },
		},
		evasion = {
			outputs = { "Evasion", "EvadeChance", "DeflectChance", "DeflectionRating" },
			breakdowns = { "Evasion", "EvadeChance", "DeflectChance" },
			mods = { "Evasion", "Defences", "DeflectionRating" },
		},
		ehp = {
			outputs = { "TotalEHP", "PhysicalMaximumHitTaken", "FireMaximumHitTaken", "ColdMaximumHitTaken", "LightningMaximumHitTaken", "ChaosMaximumHitTaken" },
			breakdowns = { "TotalEHP", "PhysicalMaximumHitTaken", "ChaosMaximumHitTaken" },
			mods = { "Life", "EnergyShield", "Armour", "Evasion", "DamageTaken" },
		},
	}

	local function resolveModSourceLabel(mod, targetBuild)
		local rawSrc = tostring((mod and mod.source) or "")
		local srcType = rawSrc:match("^([^:]+)") or "Unknown"
		local label = rawSrc
		if srcType == "Item" then
			local itemId = tonumber(rawSrc:match("^Item:(%d+)"))
			local item = itemId and targetBuild.itemsTab and targetBuild.itemsTab.items[itemId]
			local slotStr = (mod and mod.sourceSlot) and (" (" .. tostring(mod.sourceSlot) .. ")") or ""
			if item then
				label = stripPobColorCodes(item.name or item.baseName or ("Item #" .. tostring(itemId))) .. slotStr
			else
				label = stripPobColorCodes(rawSrc:match("^Item:%d+:(.+)") or rawSrc) .. slotStr
			end
		elseif srcType == "Tree" then
			local nodeId = tonumber(rawSrc:match("^Tree:(%d+)"))
			local node = nodeId and targetBuild.spec and (
				targetBuild.spec.nodes[nodeId]
				or (targetBuild.spec.switchableNodes and targetBuild.spec.switchableNodes[nodeId])
				or (targetBuild.spec.tree and targetBuild.spec.tree.nodes[nodeId])
			)
			if node and node.dn then
				label = stripPobColorCodes(node.dn) .. " (#" .. tostring(nodeId) .. ")"
			end
		elseif srcType == "Skill" then
			local skillId = rawSrc:match("^Skill:(.+)")
			local sk = skillId and targetBuild.data and targetBuild.data.skills and targetBuild.data.skills[skillId]
			label = (sk and sk.name) or skillId or rawSrc
		elseif srcType == "Rune" or srcType == "Custom" or srcType == "Config" or srcType == "Many Sources" then
			label = stripPobColorCodes(rawSrc:match("^[^:]+:(.+)") or rawSrc)
		end
		return srcType, label
	end

	local function formatModFlagsText(mod)
		if not mod then return "" end
		local names = {}
		local mf = tonumber(mod.flags) or 0
		local kf = tonumber(mod.keywordFlags) or 0
		if mf ~= 0 and type(ModFlag) == "table" then
			for name, bitVal in pairs(ModFlag) do
				if type(bitVal) == "number" and bitVal > 0 and bit.band(mf, bitVal) == bitVal then
					names[#names + 1] = name
				end
			end
		end
		if kf ~= 0 and type(KeywordFlag) == "table" then
			for name, bitVal in pairs(KeywordFlag) do
				if type(bitVal) == "number" and bitVal > 0 and bit.band(kf, bitVal) == bitVal then
					names[#names + 1] = "Keyword:" .. name
				end
			end
		end
		table.sort(names)
		return table.concat(names, ", ")
	end

	methods.calc_breakdown = function(params)
		local slotName = ctx.normalizeSlotName(params, "slot")
		ctx.ensureSlot(slotName, false)
		checkParentAlive()

		local build = ctx.build
		local rawQuery = tostring((params and params.query) or "FullDPS")
		local normQuery = rawQuery:lower():gsub("[^%w]", "")
		local rowLimit = math.max(1, math.min(100, tonumber(params and params.limit) or 25))
		local requestedSkillGroup = params and params.skillGroup ~= nil and tonumber(params.skillGroup) or nil

		local calcsTab = build.calcsTab
		local savedSkillNum = calcsTab.input and calcsTab.input.skill_number or 1
		local mainGroupIdx = build.mainSocketGroup or 1
		local warnings = {}

		if requestedSkillGroup ~= nil then
			if not build.skillsTab.socketGroupList[requestedSkillGroup] then
				error("Unknown socket group index " .. tostring(requestedSkillGroup), 0)
			end
			calcsTab.input.skill_number = requestedSkillGroup
		elseif savedSkillNum ~= mainGroupIdx and build.skillsTab.socketGroupList[savedSkillNum] and build.skillsTab.socketGroupList[mainGroupIdx] then
			local calcsGrp = build.skillsTab.socketGroupList[savedSkillNum]
			local mainGrp = build.skillsTab.socketGroupList[mainGroupIdx]
			local cAct = calcsGrp.displaySkillList and calcsGrp.displaySkillList[calcsGrp.mainActiveSkill or 1]
			local mAct = mainGrp.displaySkillList and mainGrp.displaySkillList[mainGrp.mainActiveSkill or 1]
			local cName = (cAct and cAct.activeEffect and cAct.activeEffect.grantedEffect and cAct.activeEffect.grantedEffect.name) or calcsGrp.label or ("Group #" .. tostring(savedSkillNum))
			local mName = (mAct and mAct.activeEffect and mAct.activeEffect.grantedEffect and mAct.activeEffect.grantedEffect.name) or mainGrp.label or ("Group #" .. tostring(mainGroupIdx))
			if cName ~= mName then
				warnings[#warnings + 1] = string.format(
					"PoB2 Calcs tab was pointing at socket group #%d (%s) while mainSkill is socket group #%d (%s); aligned inspection to mainSkill #%d (pass skill_group=%d to inspect %s).",
					savedSkillNum, cName, mainGroupIdx, mName, mainGroupIdx, savedSkillNum, cName
				)
			end
			calcsTab.input.skill_number = mainGroupIdx
		end

		local inspectedGroupIdx = calcsTab.input.skill_number or mainGroupIdx
		local okBuild, buildErr = pcall(function()
			calcsTab:BuildOutput()
		end)
		calcsTab.input.skill_number = savedSkillNum
		if not okBuild then
			error("calcsTab:BuildOutput() failed: " .. tostring(buildErr), 0)
		end

		local calcsEnv = calcsTab.calcsEnv
		local actor = calcsEnv and calcsEnv.player
		local output = (actor and actor.output) or calcsTab.mainOutput or {}
		local breakdown = (actor and actor.breakdown) or {}
		local mainSkill = actor and actor.mainSkill
		local activeSkillName = (mainSkill and mainSkill.activeEffect and mainSkill.activeEffect.grantedEffect and mainSkill.activeEffect.grantedEffect.name)
			or "Default"

		local aliasSpec = STAT_QUERY_ALIASES[normQuery]
		local targetOutputs = {}
		local targetBreakdowns = {}
		local targetMods = {}
		local seenOut, seenBd, seenMod = {}, {}, {}

		local function pushUnique(tbl, seen, key)
			if key and not seen[key] then
				seen[key] = true
				tbl[#tbl + 1] = key
			end
		end

		if aliasSpec then
			for _, k in ipairs(aliasSpec.outputs or {}) do pushUnique(targetOutputs, seenOut, k) end
			for _, k in ipairs(aliasSpec.breakdowns or {}) do pushUnique(targetBreakdowns, seenBd, k) end
			for _, k in ipairs(aliasSpec.mods or {}) do pushUnique(targetMods, seenMod, k) end
		end

		for k, v in pairs(output) do
			if type(k) == "string" and (type(v) == "number" or type(v) == "boolean" or type(v) == "string") then
				local kl = k:lower():gsub("[^%w]", "")
				if kl == normQuery or (normQuery ~= "" and kl:find(normQuery, 1, true)) then
					pushUnique(targetOutputs, seenOut, k)
					if breakdown[k] then pushUnique(targetBreakdowns, seenBd, k) end
					pushUnique(targetMods, seenMod, k)
				end
			end
		end
		for k, _ in pairs(breakdown) do
			if type(k) == "string" then
				local kl = k:lower():gsub("[^%w]", "")
				if kl == normQuery or (normQuery ~= "" and kl:find(normQuery, 1, true)) then
					pushUnique(targetBreakdowns, seenBd, k)
					if output[k] ~= nil then pushUnique(targetOutputs, seenOut, k) end
					pushUnique(targetMods, seenMod, k)
				end
			end
		end

		-- Also scan active modDB + skillModList keys so direct mod names ("SpellDamage", "ProjectileCount", etc.) resolve cleanly
		for _, store in ipairs({ mainSkill and mainSkill.skillModList, actor and actor.modDB }) do
			if store and type(store.mods) == "table" then
				for modKey, _ in pairs(store.mods) do
					if type(modKey) == "string" then
						local ml = modKey:lower():gsub("[^%w]", "")
						if ml == normQuery or (normQuery ~= "" and ml:find(normQuery, 1, true)) then
							pushUnique(targetMods, seenMod, modKey)
						end
					end
				end
			end
		end

		table.sort(targetOutputs, function(a, b)
			local al = (a:lower():gsub("[^%w]", "") == normQuery) and 0 or 1
			local bl = (b:lower():gsub("[^%w]", "") == normQuery) and 0 or 1
			if al ~= bl then return al < bl end
			return a < b
		end)

		local matchedOutputs = {}
		for i = 1, math.min(#targetOutputs, 15) do
			local k = targetOutputs[i]
			local v = output[k]
			if type(v) == "number" then
				matchedOutputs[#matchedOutputs + 1] = { key = k, value = safeNum(v, 0) }
			elseif type(v) == "boolean" or type(v) == "string" then
				matchedOutputs[#matchedOutputs + 1] = { key = k, value = stripPobColorCodes(v) }
			end
		end

		local formulaBreakdowns = {}
		local localDefenceRows = {}
		for i = 1, math.min(#targetBreakdowns, 8) do
			local bk = targetBreakdowns[i]
			local bEntry = breakdown[bk]
			if type(bEntry) == "table" then
				local lines = {}
				for _, ln in ipairs(bEntry) do
					if type(ln) == "string" and ln ~= "" then
						lines[#lines + 1] = stripPobColorCodes(ln)
					end
				end
				local slotRows = {}
				if type(bEntry.slots) == "table" then
					for _, sr in ipairs(bEntry.slots) do
						local itemLbl = (sr.item and sr.item.name and stripPobColorCodes(sr.item.name)) or sr.sourceName or sr.source or ""
						local slotSrc = tostring(sr.source or "")
						local slotTotal = safeNum(tonumber(sr.total), 0)
						slotRows[#slotRows + 1] = {
							source = slotSrc,
							sourceLabel = tostring(itemLbl),
							base = safeNum(tonumber(sr.base), 0),
							inc = safeNum(tonumber(sr.inc), 0),
							more = safeNum(tonumber(sr.more), 0),
							total = slotTotal,
						}
						if slotTotal > 0 and (sr.item ~= nil or (slotSrc ~= "" and slotSrc ~= "Base" and slotSrc ~= "Global")) then
							local lbl = slotSrc ~= "" and (slotSrc .. (itemLbl ~= "" and itemLbl ~= slotSrc and (": " .. tostring(itemLbl)) or "")) or tostring(itemLbl)
							localDefenceRows[#localDefenceRows + 1] = {
								statName = bk .. " (Local Defence)",
								modType = "BASE",
								value = slotTotal,
								numericValue = slotTotal,
								sourceType = "Item",
								sourceLabel = lbl,
								rawSource = "Slot:" .. slotSrc,
								flags = "",
							}
						end
					end
				end
				local reservationRows = {}
				if type(bEntry.reservations) == "table" then
					for _, rr in ipairs(bEntry.reservations) do
						reservationRows[#reservationRows + 1] = {
							skillName = stripPobColorCodes(rr.skillName or ""),
							base = tostring(rr.base or ""),
							mult = tostring(rr.mult or ""),
							efficiency = tostring(rr.efficiency or ""),
							total = tostring(rr.total or ""),
						}
					end
				end
				formulaBreakdowns[#formulaBreakdowns + 1] = {
					key = bk,
					outputValue = (type(output[bk]) == "number" and safeNum(output[bk], 0))
						or (output[bk] ~= nil and stripPobColorCodes(output[bk]))
						or dkjson.null,
					lines = lines,
					slots = slotRows,
					reservations = reservationRows,
				}
			end
		end

		local cfg = {}
		if mainSkill and mainSkill.skillCfg then
			for k, v in pairs(mainSkill.skillCfg) do cfg[k] = v end
		end
		cfg.ignoreSourceInCheckConditions = true

		local rawRows = {}
		local seenRowSig = {}
		for _, ldr in ipairs(localDefenceRows) do
			local sig = ldr.statName .. "|" .. ldr.sourceLabel .. "|" .. tostring(ldr.value)
			if not seenRowSig[sig] then
				seenRowSig[sig] = true
				rawRows[#rawRows + 1] = ldr
			end
		end
		local modStores = {}
		if mainSkill and mainSkill.skillModList then
			modStores[#modStores + 1] = mainSkill.skillModList
		end
		if actor and actor.modDB then
			modStores[#modStores + 1] = actor.modDB
		end

		for _, mName in ipairs(targetMods) do
			for _, store in ipairs(modStores) do
				if store and store.Tabulate then
					local okTab, rows = pcall(function()
						return store:Tabulate(nil, cfg, mName)
					end)
					if okTab and type(rows) == "table" then
						for _, r in ipairs(rows) do
							local mod = r.mod
							if mod then
								local srcType, srcLabel = resolveModSourceLabel(mod, build)
								local val = r.value
								local numVal = (type(val) == "number") and safeNum(val, 0) or nil
								local strVal = (type(val) ~= "number") and stripPobColorCodes(tostring(val)) or nil
								local sig = table.concat({
									tostring(mod.name or mName),
									tostring(mod.type or ""),
									tostring(numVal or strVal or ""),
									tostring(mod.source or ""),
								}, "|")
								if not seenRowSig[sig] then
									seenRowSig[sig] = true
									rawRows[#rawRows + 1] = {
										statName = tostring(mod.name or mName),
										modType = tostring(mod.type or "BASE"),
										value = numVal ~= nil and numVal or strVal,
										numericValue = numVal or 0,
										sourceType = srcType,
										sourceLabel = srcLabel,
										rawSource = tostring(mod.source or ""),
										flags = formatModFlagsText(mod),
									}
								end
							end
						end
					end
				end
			end
		end

		local typeOrder = { BASE = 1, INC = 2, MORE = 3, OVERRIDE = 4, FLAG = 5 }
		table.sort(rawRows, function(a, b)
			local ta = typeOrder[a.modType] or 9
			local tb = typeOrder[b.modType] or 9
			if ta ~= tb then return ta < tb end
			local aa = math.abs(a.numericValue or 0)
			local ab = math.abs(b.numericValue or 0)
			if math.abs(aa - ab) > 1e-6 then return aa > ab end
			return a.sourceLabel < b.sourceLabel
		end)

		local sourceTotals = {}
		for _, r in ipairs(rawRows) do
			local bucket = sourceTotals[r.sourceType]
			if not bucket then
				bucket = { BASE = 0, INC = 0, MORE_PCT = 0, count = 0 }
				sourceTotals[r.sourceType] = bucket
			end
			bucket.count = bucket.count + 1
			if r.modType == "BASE" then
				bucket.BASE = bucket.BASE + (r.numericValue or 0)
			elseif r.modType == "INC" then
				bucket.INC = bucket.INC + (r.numericValue or 0)
			elseif r.modType == "MORE" then
				local curMult = 1.0 + (bucket.MORE_PCT / 100.0)
				curMult = curMult * (1.0 + (r.numericValue or 0) / 100.0)
				bucket.MORE_PCT = (curMult - 1.0) * 100.0
			end
		end

		local trimmedRows = {}
		for i = 1, math.min(#rawRows, rowLimit) do
			local r = rawRows[i]
			trimmedRows[i] = {
				statName = r.statName,
				modType = r.modType,
				value = r.value,
				sourceType = r.sourceType,
				sourceLabel = r.sourceLabel,
				flags = r.flags,
			}
		end

		return {
			slot = slotName,
			query = rawQuery,
			skillGroup = inspectedGroupIdx,
			activeSkillName = activeSkillName,
			matchedOutputs = matchedOutputs,
			formulaBreakdowns = formulaBreakdowns,
			modifierCountTotal = #rawRows,
			modifiers = trimmedRows,
			sourceTotals = sourceTotals,
			warnings = warnings,
		}
	end
end
