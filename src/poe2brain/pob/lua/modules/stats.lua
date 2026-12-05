-- SPDX-License-Identifier: GPL-3.0-only
-- Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
-- modules/stats.lua
-- Stat extraction, build summary, weapon-swap checks, character/config editors,
-- and dewatering / PoB-warrior audit.

return function(ctx)
	local data = ctx.data
	local dkjson = ctx.dkjson
	local methods = ctx.methods
	local safeNum = ctx.safeNum
	local minElementalMaxHit = ctx.minElementalMaxHit
	local actorDpsStat = ctx.actorDpsStat
	local checkParentAlive = ctx.checkParentAlive

	local CORE_STAT_KEYS = {
		"FullDPS", "FullDotDPS", "TotalDPS", "CombinedDPS", "TotalDot", "TotalDotDPS",
		"WithBleedDPS", "WithIgniteDPS", "WithPoisonDPS", "AverageDamage", "AverageBurstDamage",
		"Speed", "HitChance", "AccuracyHitChance", "CritChance", "CritMultiplier",
		"ManaCost", "ManaPerSecondCost", "ManaPercentCost", "ManaPercentPerSecondCost", "ManaCostWarning",
		"LifeCost", "LifePerSecondCost", "ESCost", "ESPerSecondCost", "RageCost", "RagePerSecondCost",
		"ActiveTotemLimit", "TotemPlacementTime", "IceCrystalLife",
		"TotalEHP", "Life", "LifeUnreserved", "LifeUnreservedPercent", "LifeReserved", "LifeReservedPercent",
		"LifeRegenRecovery", "LifeLeechGainRate",
		"EnergyShield", "EnergyShieldRecharge", "EnergyShieldRechargeDelay", "EnergyShieldRegenRecovery",
		"Mana", "ManaUnreserved", "ManaUnreservedPercent", "ManaReserved", "ManaReservedPercent",
		"ManaRegenRecovery", "Ward",
		"Rage", "MaximumRage", "RageRegenRecovery", "InherentRageLoss",
		"ChaosInoculation", "EnergyShieldProtectsMana",
		"Spirit", "SpiritReserved", "SpiritUnreserved", "SpiritReservedPercent", "SpiritUnreservedPercent",
		"MissingFireResist", "MissingColdResist", "MissingLightningResist",
		"FireResist", "FireResistOverCap", "ColdResist", "ColdResistOverCap",
		"LightningResist", "LightningResistOverCap", "ChaosResist", "ChaosResistOverCap",
		"Armour", "PhysicalDamageReduction",
		"Evasion", "EvadeChance", "MeleeEvadeChance", "ProjectileEvadeChance", "SpellEvadeChance",
		"DeflectionRating", "DeflectChance", "DeflectEffect",
		"BlockChance", "BlockChanceMax", "BlockChanceOverCap", "EffectiveBlockChance",
		"SpellBlockChance", "SpellBlockChanceMax", "EffectiveSpellBlockChance",
		"ProjectileBlockChance", "EffectiveProjectileBlockChance",
		"PhysicalMaximumHitTaken", "FireMaximumHitTaken", "ColdMaximumHitTaken",
		"LightningMaximumHitTaken", "ChaosMaximumHitTaken", "SecondMinimalMaximumHitTaken",
		"StunThreshold", "AilmentThreshold",
		"Str", "Dex", "Int", "TotalAttr", "ReqStr", "ReqDex", "ReqInt",
		"ReqStrString", "ReqDexString", "ReqIntString",
		"MovementSpeedMod", "EffectiveMovementSpeedMod", "MovementSpeedWhileUsingSkill",
		"EffectiveLootRarityMod",
	}

	local function computeWeaponSet2Flags(build)
		if type(build) ~= "table" then
			return false, false
		end
		local hasSwapWeapon = false
		local itemsTab = build.itemsTab
		if type(itemsTab) == "table" and type(itemsTab.slots) == "table" then
			local swap1 = itemsTab.slots["Weapon 1 Swap"]
			local swap2 = itemsTab.slots["Weapon 2 Swap"]
			if (swap1 and (swap1.selItemId or 0) ~= 0) or (swap2 and (swap2.selItemId or 0) ~= 0) then
				hasSwapWeapon = true
			end
		end

		local hasWs2ExclusiveSkill = false
		local skillsTab = build.skillsTab
		if type(skillsTab) == "table" and type(skillsTab.socketGroupList) == "table" then
			for _, grp in ipairs(skillsTab.socketGroupList) do
				if type(grp) == "table" and grp.enabled ~= false then
					local isWs2Only = false
					if type(skillsTab.GetSocketGroupWeaponSetLabel) == "function" then
						local okLbl, wsLbl = pcall(skillsTab.GetSocketGroupWeaponSetLabel, skillsTab, grp)
						if okLbl and wsLbl == "Set 2" then
							isWs2Only = true
						end
					end
					if not isWs2Only and grp.set1 == false and grp.set2 ~= false then
						isWs2Only = true
					end
					if not isWs2Only and (grp.slot == "Weapon 1 Swap" or grp.slot == "Weapon 2 Swap") then
						isWs2Only = true
					end
					if isWs2Only then
						local hasActive = false
						if type(grp.displaySkillList) == "table" and #grp.displaySkillList > 0 then
							hasActive = true
						else
							for _, g in ipairs(grp.gemList or {}) do
								if type(g) == "table" and g.enabled ~= false then
									local gd = g.gemData
									local gr = (gd and gd.grantedEffect) or g.grantedEffect
									if not (gr and gr.support) then
										hasActive = true
										break
									end
								end
							end
						end
						if hasActive then
							hasWs2ExclusiveSkill = true
							break
						end
					end
				end
			end
		end

		local hasWs2TreeOverrides = false
		local spec = build.spec
		if type(spec) == "table" then
			if type(spec.CountAllocNodes) == "function" then
				local okCnt, _, _, _, _, _, c2 = pcall(function() return spec:CountAllocNodes() end)
				if okCnt and (tonumber(c2) or 0) > 0 then
					hasWs2TreeOverrides = true
				end
			end
			if not hasWs2TreeOverrides and type(spec.allocNodes) == "table" then
				for _, node in pairs(spec.allocNodes) do
					if type(node) == "table" and node.allocMode == 2 then
						hasWs2TreeOverrides = true
						break
					end
				end
			end
		end

		local ws2Populated = hasSwapWeapon or hasWs2ExclusiveSkill
		local ws2TreeConfigured = (not ws2Populated) and hasWs2TreeOverrides
		return ws2Populated, ws2TreeConfigured
	end

	local function extractStatsTable(out, extraFields, env)
		local build = ctx.build
		if not out then
			env = build and build.calcsTab and build.calcsTab.mainEnv
			out = (env and env.player and env.player.output) or {}
		end
		local res = {}
		if env then
			res.CalculatedSkillGroup = env.mainSocketGroup
			res.CalculatedWeaponSet = env.weaponSet
			if env.player and env.player.mainSkill and env.player.mainSkill.activeEffect and env.player.mainSkill.activeEffect.grantedEffect then
				res.CalculatedSkillName = env.player.mainSkill.activeEffect.grantedEffect.name
			end
			res.SpiritCalculated = env.weaponSet ~= nil and type(out.Spirit) == "number"
				and type(out.SpiritReserved) == "number" and type(out.SpiritUnreserved) == "number"
		end
		for _, k in ipairs(CORE_STAT_KEYS) do
			local v = out[k]
			if type(v) == "number" then
				res[k] = safeNum(v, 0)
			elseif type(v) == "boolean" or type(v) == "string" then
				res[k] = v
			else
				res[k] = 0
			end
		end
		-- Upstream PoB2 (`CalcPerform.lua:1950`) applies `GemAttributeRequirementsSatisfiedByHighestAttribute`
		-- (Gemling `Adaptive Capability`) to `source == "Gem"` only and misses `source == "Support Gems"`.
		-- Recompute effective per-attribute requirements when `Adaptive Capability` is active.
		if env and env.modDB and type(env.modDB.Flag) == "function" and env.requirementsTable and env.modDB:Flag(nil, "GemAttributeRequirementsSatisfiedByHighestAttribute") and not env.modDB:Flag(nil, "IgnoreAttributeRequirements") then
			local highestAttr = math.max(safeNum(out.Str, 0), safeNum(out.Dex, 0), safeNum(out.Int, 0))
			local reqMultItem = safeNum(out.GlobalItemAttributeRequirements, 1)
			local reqMultGem = safeNum(out.GlobalGemAttributeRequirements, 1)
			local reqMultWeapon = safeNum(out.GlobalWeaponAttributeRequirements, 1)
			local strSatisfiesMelee = env.modDB:Flag(nil, "StrengthSatisfiesMeleeWeaponsAndSkills")
			for _, attr in ipairs({"Str", "Dex", "Int"}) do
				local effReq = 0
				for _, reqSource in ipairs(env.requirementsTable) do
					local rawReq = reqSource[attr]
					if rawReq and rawReq > 0 then
						local req = 0
						local isGemSource = (reqSource.source == "Gem" or reqSource.source == "Support Gems")
						if reqSource.source == "Item" then
							req = math.floor(rawReq * (reqSource.sourceItem and reqSource.sourceItem.base and reqSource.sourceItem.base.weapon and reqMultWeapon or reqMultItem))
						elseif reqSource.source == "Gem" then
							req = math.floor(rawReq * reqMultGem)
						elseif reqSource.source == "Support Gems" then
							req = math.floor(rawReq)
						end
						local meleeStrOk = strSatisfiesMelee and attr ~= "Str" and safeNum(out.Str, 0) >= req and (
							(reqSource.source == "Item" and reqSource.sourceItem and reqSource.sourceItem.base and reqSource.sourceItem.base.weapon and env.data and env.data.weaponTypeInfo and env.data.weaponTypeInfo[reqSource.sourceItem.base.type] and env.data.weaponTypeInfo[reqSource.sourceItem.base.type].melee)
							or (reqSource.source == "Gem" and reqSource.sourceGem and reqSource.sourceGem.gemData and reqSource.sourceGem.gemData.tags and reqSource.sourceGem.gemData.tags.melee)
						)
						local highestGemOk = isGemSource and highestAttr >= req
						if not meleeStrOk and not highestGemOk and req > effReq then
							effReq = req
						end
					end
				end
				res["Req" .. attr] = effReq
				res["Req" .. attr .. "String"] = tostring(effReq)
			end
		end
		res.ElementalMaximumHitTaken = minElementalMaxHit(out)
		-- Reconcile SpiritReserved when over-reserved (PoB2 caps SpiritReserved at Spirit while SpiritUnreserved goes negative)
		if res.SpiritUnreserved < 0 and res.Spirit >= 0 then
			res.SpiritReserved = math.max(res.SpiritReserved, res.Spirit - res.SpiritUnreserved)
		end
		-- Engine-backed per-skill Spirit breakdown & Weapon Set 2 occupancy flags
		local ws2Pop, ws2Tree = computeWeaponSet2Flags(build)
		res.ws2Populated = ws2Pop
		res.ws2TreeConfigured = ws2Tree
		if env and type(ctx.extractSpiritBreakdown) == "function" then
			local okSb, sb = pcall(ctx.extractSpiritBreakdown, env, out)
			res.spiritBreakdown = (okSb and type(sb) == "table") and sb or {}
		else
			res.spiritBreakdown = {}
		end
		-- Effective primary DPS convenience field (FullDPS if > 0 else CombinedDPS/TotalDPS, with Minion fallback)
		local fullDps = safeNum(out.FullDPS, 0)
		local playerEff = safeNum(out[actorDpsStat(out)], 0)
		res.PlayerSkillDPS = playerEff

		local minionEff = 0
		if type(out.Minion) == "table" then
			local mFull = safeNum(out.Minion.FullDPS, 0)
			local mComb = safeNum(out.Minion.CombinedDPS, 0)
			local mTot = safeNum(out.Minion.TotalDPS, 0)
			minionEff = (mFull > 0 and mFull) or safeNum(out.Minion[actorDpsStat(out.Minion)], 0)
			res.MinionSkillDPS = minionEff
			res.Minion = {
				TotalDPS = mTot,
				FullDPS = mFull,
				CombinedDPS = mComb,
				Life = safeNum(out.Minion.Life, 0),
				EnergyShield = safeNum(out.Minion.EnergyShield, 0),
				TotalEHP = safeNum(out.Minion.TotalEHP, 0),
			}
		end
		res.EffectiveDPS = (fullDps > 0 and fullDps) or math.max(playerEff, minionEff)
		res.EffectiveDPSSource = fullDps > 0 and "full_dps"
			or minionEff > playerEff and "minion"
			or playerEff > 0 and "player"
			or "none"

		if type(extraFields) == "table" then
			for _, k in ipairs(extraFields) do
				local v = out[k]
				if type(v) == "number" then
					res[k] = safeNum(v, 0)
				elseif type(v) == "boolean" or type(v) == "string" then
					res[k] = v
				end
			end
		end
		return res
	end

	local function extractCharacterInfo()
		local build = ctx.build
		local spec = build.spec
		local usedPoints, ascUsedPoints = 0, 0
		if spec and spec.CountAllocNodes then
			usedPoints, ascUsedPoints = spec:CountAllocNodes()
		end
		local lvl = math.max(1, math.min(100, math.floor(tonumber(build.characterLevel) or 1)))
		local respecTbl = (data and data.goldRespecPrices) or (build.data and build.data.goldRespecPrices) or {}
		local goldPerPt = tonumber(respecTbl[lvl]) or 0
		return {
			name = build.buildName or "Unnamed Build",
			level = build.characterLevel or 1,
			classId = spec and spec.curClassId or 0,
			className = spec and spec.curClassName or "Scion",
			ascendClassId = spec and spec.curAscendClassId or 0,
			ascendancyName = spec and spec.curAscendClassName or "None",
			treeVersion = spec and spec.treeVersion or latestTreeVersion,
			passivePointsUsed = usedPoints or 0,
			ascendancyPointsUsed = ascUsedPoints or 0,
			goldRespecPerPoint = goldPerPt,
			ascendancyRespecPerPoint = goldPerPt * 5,
		}
	end

	local function extractTreeInfo()
		local spec = ctx.build.spec
		local allocIds = {}
		local notables = {}
		local keystones = {}
		local ascendancyNodes = {}
		if spec and spec.allocNodes then
			for nodeId, node in pairs(spec.allocNodes) do
				if type(nodeId) == "number" then
					allocIds[#allocIds + 1] = nodeId
					local entry = {
						id = nodeId,
						stringId = node.stringId or dkjson.null,
						name = node.dn or "",
						type = node.type or "Normal",
						stats = node.sd or {},
						weaponSet = node.allocMode or 0,
					}
					if node.ascendancyName then
						entry.ascendancyName = node.ascendancyName
						entry.isMultipleChoiceOption = node.isMultipleChoiceOption
						ascendancyNodes[#ascendancyNodes + 1] = entry
					elseif node.type == "Keystone" then
						keystones[#keystones + 1] = entry
					elseif node.type == "Notable" then
						notables[#notables + 1] = entry
					end
				end
			end
		end
		table.sort(allocIds)
		table.sort(notables, function(a, b) return a.id < b.id end)
		table.sort(keystones, function(a, b) return a.id < b.id end)
		table.sort(ascendancyNodes, function(a, b) return a.id < b.id end)
		return {
			treeVersion = spec and spec.treeVersion or latestTreeVersion,
			allocatedCount = #allocIds,
			allocatedNodeIds = allocIds,
			notables = notables,
			keystones = keystones,
			ascendancyNodes = ascendancyNodes,
		}
	end

	local function extractItemsInfo(includeRaw)
		local build = ctx.build
		local equipped = {}
		for _, slotCtrl in ipairs(build.itemsTab.orderedSlots or {}) do
			local slotName = slotCtrl.slotName
			local itemId = slotCtrl.selItemId or 0
			if itemId ~= 0 and build.itemsTab.items[itemId] then
				local item = build.itemsTab.items[itemId]
				local runesList = {}
				if type(item.runes) == "table" then
					for _, rName in ipairs(item.runes) do
						if type(rName) == "string" and rName ~= "" and rName ~= "None" then
							runesList[#runesList + 1] = rName
						end
					end
				end
				local entry = {
					slot = slotName,
					itemId = itemId,
					name = item.name or "",
					title = item.title or "",
					baseName = item.baseName or "",
					type = item.type or "",
					rarity = item.rarity or "NORMAL",
					active = slotCtrl.active == true,
					corrupted = item.corrupted == true,
					runeSockets = item.itemSocketCount or 0,
					runes = runesList,
				}
				if includeRaw then
					entry.raw = item:BuildRaw()
				end
				equipped[#equipped + 1] = entry
			end
		end
		return equipped
	end

	local function extractQuestRewardsInfo()
		local build = ctx.build
		local quests = {}
		local unselected = {}
		local questList = (build and build.data and build.data.questRewards) or (data and data.questRewards) or {}
		local cfgInput = (build and build.configTab and build.configTab.input) or {}
		for _, q in ipairs(questList) do
			if q.useConfig ~= false and (q.Stat or q.Options) then
				local key = "quest" .. tostring(q.Description or "") .. tostring(q.Area or "") .. tostring(q.Info or "")
				local curVal = cfgInput[key]
				if q.Stat then
					local active = (curVal ~= false)
					local row = {
						key = key,
						act = q.Description or "",
						area = q.Area or "",
						source = q.Info or "",
						kind = "fixed",
						selected = active,
						reward = q.Stat,
						options = {},
					}
					quests[#quests + 1] = row
					if not active then
						unselected[#unselected + 1] = row
					end
				elseif q.Options then
					local chosen = (type(curVal) == "string" and curVal ~= "" and curVal ~= "None") and curVal or nil
					local opts = {}
					for i, opt in ipairs(q.Options) do
						opts[i] = opt
					end
					local row = {
						key = key,
						act = q.Description or "",
						area = q.Area or "",
						source = q.Info or "",
						kind = "choice",
						selected = chosen ~= nil,
						reward = chosen or dkjson.null,
						options = opts,
					}
					quests[#quests + 1] = row
					if not chosen then
						unselected[#unselected + 1] = row
					end
				end
			end
		end
		return quests, unselected
	end

	local function extractConfigInfo()
		local build = ctx.build
		local input = {}
		for k, v in pairs(build.configTab.input or {}) do
			if k ~= "customMods" and v ~= nil then
				input[k] = v
			end
		end
		local quests, unselected = extractQuestRewardsInfo()
		return {
			input = ctx.jsonObj(input),
			customMods = ctx.getActiveCustomModsText(),
			questRewards = quests,
			unselectedQuestRewards = unselected,
		}
	end

	-- Config variables that are permanent character state and should NOT be stripped
	-- unless overridden in a PoB-warrior direction (handled explicitly below).
	local PERMANENT_CONFIG_VARS = {
		resistancePenalty = true,
		enemyIsBoss = true,
		enemyLevel = true,
		detonateDeadCorpseLife = true,
		ailmentMode = true,
		cooldownMode = true,
		physMode = true,
		lifeRegenMode = true,
		resourceGainMode = true,
		EHPUnluckyWorstOf = true,
		DisableEHPGainOnBlock = true,
		armourCalculationMode = true,
		warcryMode = true,
		enemySizePreset = true,
		presetBossSkills = true,
	}

	local ENEMY_FAVORABLE_OVERRIDE_VARS = {
		enemyPhysicalReduction = true,
		enemyLightningResist = true,
		enemyColdResist = true,
		enemyFireResist = true,
		enemyChaosResist = true,
		enemyArmour = true,
		enemyEvasion = true,
		enemyDamageRollRange = true,
	}

	local function isQuestVar(varName)
		if type(varName) ~= "string" then return false end
		if varName:sub(1, 5) == "quest" then return true end
		local meta = ctx.configMetaByVar[varName]
		return meta and meta.section == "Quest Rewards"
	end

	local function computeChargeSkipPct(chargeKind)
		local build = ctx.build
		local env = build and build.calcsTab and build.calcsTab.mainEnv
		if not env or not build then return 0 end
		local total = 0
		local kindLow = tostring(chargeKind or ""):lower()

		local function accumulateLine(line)
			local l = tostring(line or ""):lower()
			local pct = l:match("(%d+)%%%s+chance to not remove charges")
			if pct then
				total = total + (tonumber(pct) or 0)
				return
			end
			if kindLow ~= "" then
				local kpct = l:match("(%d+)%%%s+chance to not remove a?n?%s*" .. kindLow .. " charges?")
				if kpct then
					total = total + (tonumber(kpct) or 0)
				end
			end
		end

		local activeSet = (build.itemsTab and build.itemsTab.activeItemSet and build.itemsTab.activeItemSet.useSecondWeaponSet) and 2 or 1
		local unparsedBondedSkillQual = 0
		for _, slot in ipairs((build.itemsTab and build.itemsTab.orderedSlots) or {}) do
			local sName = tostring(slot.slotName or "")
			local inactiveWeapon = (activeSet == 1 and sName:find("Swap")) or (activeSet == 2 and (sName == "Weapon 1" or sName == "Weapon 2"))
			if not inactiveWeapon and (slot.selItemId or 0) ~= 0 then
				local item = build.itemsTab.items[slot.selItemId]
				if item and item.raw then
					local rawStr = tostring(item.raw)
					local unlocksIdolBonded = rawStr:lower():find("idols socketed in this item gain the benefits of their bonded modifiers", 1, true) ~= nil
					for ln in rawStr:gmatch("[^\r\n]+") do
						accumulateLine(ln)
						if unlocksIdolBonded then
							local bq = ln:lower():match("bonded:%s*%+(%d+)%%%s+to quality of all skills")
							if bq then
								unparsedBondedSkillQual = unparsedBondedSkillQual + (tonumber(bq) or 0)
							end
						end
					end
				end
			end
		end

		for _, node in pairs((build.spec and build.spec.allocNodes) or {}) do
			for _, sd in ipairs(node.sd or {}) do
				accumulateLine(sd)
			end
		end

		local hasGemlingQual = env.modDB and env.modDB:Flag(nil, "GemlingQuality")
		local function addActiveSkillSkip(actSkill)
			if not actSkill or not actSkill.activeEffect then return 0 end
			local bonus = 0
			local ge = actSkill.activeEffect.grantedEffect
			local qual = safeNum(actSkill.activeEffect.quality, 0) + unparsedBondedSkillQual
			if ge then
				for _, qrow in ipairs(ge.qualityStats or {}) do
					if qrow[1] == "charge_skip_consume_chance_%" or (kindLow ~= "" and qrow[1] == ("base_" .. kindLow .. "_charge_skip_consume_chance_%")) then
						bonus = bonus + math.floor((tonumber(qrow[2]) or 0) * qual)
					end
				end
				if hasGemlingQual then
					for _, aqrow in ipairs(ge.altQualityStats or {}) do
						if aqrow[1] == "charge_skip_consume_chance_%" or (kindLow ~= "" and aqrow[1] == ("base_" .. kindLow .. "_charge_skip_consume_chance_%")) then
							bonus = bonus + math.floor((tonumber(aqrow[2]) or 0) * qual)
						end
					end
				end
			end
			for _, eff in ipairs(actSkill.effectList or {}) do
				local sge = eff.grantedEffect
				if sge and sge.support and sge.statSets then
					for _, sset in pairs(sge.statSets) do
						for _, cs in ipairs(sset.constantStats or {}) do
							if cs[1] == "charge_skip_consume_chance_%" then
								bonus = bonus + (tonumber(cs[2]) or 0)
							end
						end
					end
				end
			end
			return bonus
		end

		local bestSkillBonus = addActiveSkillSkip(env.player and env.player.mainSkill)
		if kindLow == "frenzy" and env.player and env.player.activeSkillList then
			for _, sk in ipairs(env.player.activeSkillList) do
				if sk.activeEffect and sk.activeEffect.grantedEffect and sk.activeEffect.grantedEffect.name == "Barrage" then
					bestSkillBonus = math.max(bestSkillBonus, addActiveSkillSkip(sk))
				end
			end
		end
		return total + bestSkillBonus
	end

	local function isRageSustainable(val, rawOut)
		local build = ctx.build
		local regen = safeNum(rawOut.RageRegenRecovery, 0)
		local drainPerSec = safeNum(rawOut.RagePerSecondCost, 0)
		local rageCostPerUse = safeNum(rawOut.RageCost, 0)
		local speed = safeNum(rawOut.Speed, 0)
		local totalDrainPerSec = drainPerSec + (rageCostPerUse > 0 and (rageCostPerUse * math.max(speed, 1.0)) or 0)
		if regen > totalDrainPerSec then
			return true
		end

		local env = build and build.calcsTab and build.calcsTab.calcs and build.calcsTab.calcs.buildOutput(build, "CALCULATOR") or nil
		if not env or not env.modDB then
			return false
		end

		local configured = tonumber(val) or 0
		local minRage = safeNum(env.modDB:Sum("BASE", nil, "MinimumRage"), 0)
		if minRage > 0 and configured <= minRage then
			return true
		end

		local ragePerHit = 0
		local hasWarcryOrHitSource = false
		local hasFontOfRage = false
		local hasKillOnlyLine = false

		local function scanRageLine(line)
			local l = tostring(line or ""):lower()
			if not l:find("rage", 1, true) then return end
			if l:find("when you kill", 1, true) or l:find("on kill", 1, true) then
				hasKillOnlyLine = true
				return
			end
			local nHit = l:match("grants?%s+(%d+)%s+rage%s+on%s+.-hit") or l:match("gain%s+(%d+)%s+rage%s+on%s+.-hit")
			if nHit then
				ragePerHit = ragePerHit + (tonumber(nHit) or 0)
				hasWarcryOrHitSource = true
				return
			end
			if l:find("rage when you use a warcry", 1, true) or l:find("rage when you warcry", 1, true) or l:find("rage when hit by an enemy", 1, true) then
				hasWarcryOrHitSource = true
			end
		end

		local activeSet = (build.itemsTab and build.itemsTab.activeItemSet and build.itemsTab.activeItemSet.useSecondWeaponSet) and 2 or 1
		for _, slot in ipairs((build.itemsTab and build.itemsTab.orderedSlots) or {}) do
			local sName = tostring(slot.slotName or "")
			local inactiveWeapon = (activeSet == 1 and sName:find("Swap")) or (activeSet == 2 and (sName == "Weapon 1" or sName == "Weapon 2"))
			if not inactiveWeapon and (slot.selItemId or 0) ~= 0 then
				local item = build.itemsTab.items[slot.selItemId]
				if item and item.raw then
					for ln in tostring(item.raw):gmatch("[^\r\n]+") do
						scanRageLine(ln)
					end
				end
			end
		end

		for _, node in pairs((build.spec and build.spec.allocNodes) or {}) do
			for _, sd in ipairs(node.sd or {}) do
				scanRageLine(sd)
			end
		end

		for _, sk in ipairs((env.player and env.player.activeSkillList) or {}) do
			for _, eff in ipairs(sk.effectList or {}) do
				local ge = eff.grantedEffect
				if ge then
					local nm = tostring(ge.name or "")
					if nm:find("^Font of Rage") then
						hasFontOfRage = true
					end
					if ge.statSets then
						for _, sset in pairs(ge.statSets) do
							for _, cs in ipairs(sset.constantStats or {}) do
								local statId = tostring(cs[1] or "")
								if statId:find("rage_on_.*hit") or statId:find("gain_.*rage.*hit") then
									ragePerHit = ragePerHit + (tonumber(cs[2]) or 0)
									hasWarcryOrHitSource = true
								end
							end
						end
					end
				end
			end
		end

		local canGainFlag = env.modDB:Flag(nil, "Condition:CanGainRage")
		local hasSustainedSource = hasWarcryOrHitSource or hasFontOfRage or (canGainFlag and not hasKillOnlyLine)
		if not hasSustainedSource then
			return false
		end
		if totalDrainPerSec <= 0 then
			return true
		end
		local estGainPerSec = regen + ragePerHit * math.max(speed, 1.0) + (hasFontOfRage and 3.0 or 0.0)
		return estGainPerSec >= totalDrainPerSec
	end

	local function isSuspectConfigEntry(varName, val, rawOut)
		if val == nil or val == false or val == "" or val == "None" then
			return false
		end
		if ENEMY_FAVORABLE_OVERRIDE_VARS[varName] then
			return true
		end
		if val == 0 then return false end
		if isQuestVar(varName) or PERMANENT_CONFIG_VARS[varName] then
			return false
		end
		-- Keep conditionLowLife if character genuinely reserves >= 65% life; keep conditionFullLife if CI!
		if varName == "conditionLowLife" and safeNum(rawOut.LifeUnreservedPercent, 100) <= safeNum(rawOut.LowLifePercentage, 35) then
			return false
		end
		if varName == "conditionFullLife" and safeNum(rawOut.ChaosResist, 0) >= 100 and safeNum(rawOut.Life, 100) == 1 then
			return false
		end
		-- Keep multiplierRage when the build has boss-sustainable Rage generation covering drain
		if varName == "multiplierRage" and isRageSustainable(val, rawOut) then
			return false
		end
		-- Keep Power/Frenzy/Endurance charges when skill + gear + Gemling quality reach >= 100% chance not to remove Charges
		if (varName == "usePowerCharges" or varName == "overridePowerCharges") and computeChargeSkipPct("power") >= 100 then
			return false
		end
		if (varName == "useFrenzyCharges" or varName == "overrideFrenzyCharges") and computeChargeSkipPct("frenzy") >= 100 then
			return false
		end
		if (varName == "useEnduranceCharges" or varName == "overrideEnduranceCharges") and computeChargeSkipPct("endurance") >= 100 then
			return false
		end
		local ct = ctx.build and ctx.build.configTab
		if ct and ct.defaultState and ct.defaultState[varName] ~= nil and val == ct.defaultState[varName] then
			return false
		end
		local meta = ctx.configMetaByVar[varName]
		if meta then
			-- Skip neutral defaults (e.g. multiplierCurrentManaPercentage=100, companionInPresence=true)
			if meta.defaultState ~= nil and val == meta.defaultState then
				return false
			end
			if meta.defaultIndex ~= nil and meta.list and meta.list[meta.defaultIndex] and val == meta.list[meta.defaultIndex].val then
				return false
			end
			-- Use PoB2's own ConfigTab visibility predicate (`ifNode`/`ifCond`/`ifMult`/`ifSkill`/`ifFlag`/`ifMod`)
			-- to skip stale/exported config keys that have zero active modifiers on this build!
			local varCtrl = ct and ct.varControls and ct.varControls[varName]
			if varCtrl and type(varCtrl.IsShown) == "function" then
				local showAllCtrl = ct.controls and ct.controls.showAllConfigurations
				local savedShowAll = showAllCtrl and showAllCtrl.state
				if showAllCtrl then showAllCtrl.state = false end
				local okShown, isShown = pcall(varCtrl.IsShown, varCtrl)
				if showAllCtrl then showAllCtrl.state = savedShowAll end
				if okShown and not isShown then
					return false
				end
			end
			if meta.section == "When In Combat" or meta.section == "For Effective DPS" or meta.section == "Skill Options" or meta.section == "General" then
				return true
			end
		end
		return true
	end

	local function unparsedBuildModifiers()
		local build = ctx.build
		local lines = {}
		for _, slot in ipairs(build.itemsTab.orderedSlots) do
			local item = build.itemsTab.items[slot.selItemId]
			if item then
				local groups = {
					item.buffModLines, item.enchantModLines, item.runeModLines,
					item.implicitModLines, item.explicitModLines,
				}
				for _, group in ipairs(groups) do
					for _, mod in ipairs(group) do
						if mod.extra and not mod.disabled and item:CheckModLineVariant(mod) then
							lines[#lines + 1] = {source = slot.slotName, item_name = item.name, line = mod.line}
						end
					end
				end
			end
		end
		local meta = build.savers.Poe2Brain
		if meta and meta.unplacedChakraRunes then
			for _, runeName in ipairs(meta.unplacedChakraRunes) do
				lines[#lines + 1] = {source = "Chakra", line = runeName}
			end
		end
		for line in ctx.getActiveCustomModsText():gmatch("[^\r\n]+") do
			local trimmed = StripEscapes(line):match("^%s*(.-)%s*$")
			if trimmed ~= "" then
				local mods, extra = modLib.parseMod(trimmed)
				if not mods or extra then
					lines[#lines + 1] = {source = "Custom modifiers", line = trimmed}
				end
			end
		end
		return lines
	end

	local function evalCalculatorBuildStats()
		checkParentAlive()
		local build = ctx.build
		local env = build.calcsTab.calcs.buildOutput(build, "CALCULATOR")
		local out = (env and env.player and env.player.output) or {}
		out.EnergyShieldProtectsMana = (env and env.modDB and type(env.modDB.Flag) == "function")
			and env.modDB:Flag(nil, "EnergyShieldProtectsMana")
			or false
		local manaCost = safeNum(out.ManaCost, 0)
		if manaCost > 0 then
			local pool = safeNum(out.ManaUnreserved, 0) + (out.EnergyShieldProtectsMana and safeNum(out.EnergyShield, 0) or 0)
			if pool < manaCost then
				out.ManaCostWarning = true
			end
		end
		return extractStatsTable(out, nil, env)
	end

	local function computeWeaponSwapInfo(curStats)
		local curBuild = ctx.build
		local activeItemSet = curBuild and curBuild.itemsTab and curBuild.itemsTab.activeItemSet
		if not activeItemSet or not curStats or not curStats.CalculatedWeaponSet then
			return nil
		end
		local swap1 = curBuild.itemsTab.slots["Weapon 1 Swap"]
		local swap2 = curBuild.itemsTab.slots["Weapon 2 Swap"]
		local hasSwapItem = ((swap1 and (swap1.selItemId or 0) ~= 0) or (swap2 and (swap2.selItemId or 0) ~= 0))
		local ws1Used, ws2Used = 0, 0
		if curBuild.spec and curBuild.spec.CountAllocNodes then
			local okCnt, _, _, _, _, c1, c2 = pcall(function() return curBuild.spec:CountAllocNodes() end)
			if okCnt then
				ws1Used = tonumber(c1) or 0
				ws2Used = tonumber(c2) or 0
			end
		end
		local ws2Pop, ws2Tree = computeWeaponSet2Flags(curBuild)
		if not (hasSwapItem or ws2Pop or ws1Used > 0 or ws2Used > 0) then
			return nil
		end
		local origUseSecond = activeItemSet.useSecondWeaponSet == true
		local okSwap, altStats = pcall(function()
			activeItemSet.useSecondWeaponSet = curStats.CalculatedWeaponSet == 1
			if curBuild.itemsTab.BuildModList then
				curBuild.itemsTab:BuildModList()
			end
			return evalCalculatorBuildStats()
		end)
		activeItemSet.useSecondWeaponSet = origUseSecond
		if curBuild.itemsTab.BuildModList then
			pcall(function() curBuild.itemsTab:BuildModList() end)
		end
		if okSwap and type(altStats) == "table" then
			return {
				hasWeaponSwap = true,
				activeSet = curStats.CalculatedWeaponSet,
				alternateSet = curStats.CalculatedWeaponSet == 1 and 2 or 1,
				weaponSet1Passives = ws1Used,
				weaponSet2Passives = ws2Used,
				ws2Populated = ws2Pop,
				ws2TreeConfigured = ws2Tree,
				alternateStats = altStats.CalculatedWeaponSet ~= curStats.CalculatedWeaponSet and altStats or nil,
			}
		end
		return nil
	end

	methods.get_build_summary = function(params)
		local slotName = ctx.normalizeSlotName(params, "slot")
		local entry = ctx.ensureSlot(slotName, false)
		local statsOut = extractStatsTable(nil, params and params.fields)
		local out = {
			slot = slotName,
			rev = entry.rev,
			character = extractCharacterInfo(),
			stats = statsOut,
			skills = ctx.extractSkillsInfo(),
			tree = extractTreeInfo(),
			items = extractItemsInfo(params and params.includeItemRaw == true),
			config = extractConfigInfo(),
		}
		if params and params.includeWeaponSwap == true then
			out.weaponSwap = computeWeaponSwapInfo(statsOut)
		end
		return out
	end

	methods.list_classes = function()
		local tree = ctx.build.spec.tree
		local out = {}
		for cid, c in pairs(tree.classes or {}) do
			if type(cid) == "number" and type(c) == "table" and c.name then
				local ascs = {}
				for aid, a in ipairs(c.classes or {}) do
					ascs[#ascs + 1] = {
						id = aid,
						name = a.name,
						internalId = a.internalId or dkjson.null,
					}
				end
				out[#out + 1] = {
					classId = cid,
					name = c.name,
					ascendancies = ascs,
				}
			end
		end
		table.sort(out, function(a, b) return a.classId < b.classId end)
		return { classes = out }
	end

	methods.set_character = function(params)
		local slotName = ctx.normalizeSlotName(params, "slot")
		local entry = ctx.ensureSlot(slotName, true)
		ctx.pushUndoSnapshot(entry)
		ctx.applyCharacterOptions(params)
		ctx.finalizeSlotMutation(entry)
		return {
			slot = slotName,
			rev = entry.rev,
			character = extractCharacterInfo(),
			stats = extractStatsTable(),
		}
	end

	methods.set_config = function(params)
		local slotName = ctx.normalizeSlotName(params, "slot")
		local entry = ctx.ensureSlot(slotName, true)
		local build = ctx.build
		ctx.pushUndoSnapshot(entry)
		if params and type(params.values) == "table" then
			for k, v in pairs(params.values) do
				if k == "customMods" then
					local txt = (v == dkjson.null) and "" or tostring(v)
					ctx.setActiveCustomModsText(txt)
				elseif v == dkjson.null then
					build.configTab.input[k] = nil
				else
					build.configTab.input[k] = v
				end
			end
		end
		if params and type(params.resetKeys) == "table" then
			for _, k in ipairs(params.resetKeys) do
				build.configTab.input[k] = nil
			end
		end
		if params and params.customMods ~= nil then
			local txt = (params.customMods == dkjson.null) and "" or tostring(params.customMods)
			ctx.setActiveCustomModsText(txt)
		end
		build.configTab:BuildModList()
		ctx.finalizeSlotMutation(entry)
		return {
			ok = true,
			slot = slotName,
			rev = entry.rev,
			config = extractConfigInfo(),
			stats = extractStatsTable(),
		}
	end

	local function captureDewaterState(build)
		local origInput = copyTable(build.configTab.input)
		local origPlaceholder = copyTable(build.configTab.placeholder)
		local activeConfigSet = build.configTab.configSets and build.configTab.configSets[build.configTab.activeConfigSetId]
		local origCustomModsList = (activeConfigSet and activeConfigSet.customModsList)
			and copyTable(activeConfigSet.customModsList)
			or nil
		local origSlotActive = {}
		for sName, sCtrl in pairs(build.itemsTab.slots or {}) do
			origSlotActive[sName] = sCtrl.active
		end
		local function resetTables()
			local curBuild = ctx.build
			wipeTable(curBuild.configTab.input)
			for k, v in pairs(origInput) do curBuild.configTab.input[k] = v end
			wipeTable(curBuild.configTab.placeholder)
			for k, v in pairs(origPlaceholder) do curBuild.configTab.placeholder[k] = v end
			local curSet = curBuild.configTab.configSets and curBuild.configTab.configSets[curBuild.configTab.activeConfigSetId]
			if curSet then
				curSet.customModsList = origCustomModsList
					and copyTable(origCustomModsList)
					or { { title = "Default", enabled = true, text = "" } }
			end
			for sName, wasActive in pairs(origSlotActive) do
				if curBuild.itemsTab.slots[sName] then
					curBuild.itemsTab.slots[sName].active = wasActive
				end
			end
		end
		local function restore(fullRefresh)
			resetTables()
			ctx.build.configTab:BuildModList()
			if fullRefresh then
				ctx.refreshBuild()
			end
		end
		return {
			origInput = origInput,
			resetTables = resetTables,
			restore = restore,
		}
	end

	local function collectDewaterActions(build, origInput, rawStats, keepSet, enforcePinnacle)
		local actions = {}

		local curBoss = origInput.enemyIsBoss
		if enforcePinnacle and not keepSet["enemyIsBoss"] and curBoss ~= "Pinnacle" and curBoss ~= "Uber" then
			actions[#actions + 1] = {
				id = "config:enemyIsBoss",
				category = "boss_preset",
				key = "enemyIsBoss",
				label = "Enemy Boss Preset -> Pinnacle Boss",
				originalValue = curBoss or "None",
				sustainableValue = "Pinnacle",
				apply = function()
					ctx.build.configTab.input.enemyIsBoss = "Pinnacle"
				end,
			}
		end

		local curResPen = tonumber(origInput.resistancePenalty)
		if (build.characterLevel or 1) >= 65 and not keepSet["resistancePenalty"] and curResPen ~= nil and curResPen > -60 then
			actions[#actions + 1] = {
				id = "config:resistancePenalty",
				category = "resistance_penalty",
				key = "resistancePenalty",
				label = "Endgame Resistance Penalty (-60%)",
				originalValue = curResPen,
				sustainableValue = -60,
				apply = function()
					ctx.build.configTab.input.resistancePenalty = -60
				end,
			}
		end

		local customTxt = ctx.getActiveCustomModsText()
		if customTxt ~= "" and not keepSet["customMods"] then
			actions[#actions + 1] = {
				id = "config:customMods",
				category = "custom_mods",
				key = "customMods",
				label = "Custom Modifiers (" .. customTxt:gsub("\n", "; ") .. ")",
				originalValue = customTxt,
				sustainableValue = "",
				apply = function()
					ctx.setActiveCustomModsText("")
				end,
			}
		end

		-- Detect Reverie-style constant non-unique Life Flask items before evaluating flask/config culprits
		local hasConstantNonUniqueLifeFlaskMod = false
		local hasNonUniqueLifeFlaskEquipped = false
		local hasActiveConstantFlask = false
		local activeSetForFlask = (build.itemsTab and build.itemsTab.activeItemSet and build.itemsTab.activeItemSet.useSecondWeaponSet) and 2 or 1
		for _, slotCtrl in ipairs((build.itemsTab and build.itemsTab.orderedSlots) or {}) do
			local sName = tostring(slotCtrl.slotName or "")
			local inactiveWep = (activeSetForFlask == 1 and sName:find("Swap")) or (activeSetForFlask == 2 and (sName == "Weapon 1" or sName == "Weapon 2"))
			if not inactiveWep and (slotCtrl.selItemId or 0) ~= 0 then
				local it = build.itemsTab.items[slotCtrl.selItemId]
				if it then
					local rawLow = tostring(it.raw or ""):lower()
					local nameLow = tostring(it.title or it.name or ""):lower()
					if rawLow:find("non-unique life flasks apply their effects constantly", 1, true)
						or (tostring(it.rarity or ""):upper() == "UNIQUE" and nameLow:find("reverie", 1, true) and rawLow:find("life flask", 1, true)) then
						hasConstantNonUniqueLifeFlaskMod = true
					end
					if sName:find("^Flask") ~= nil then
						local isNonUniqueLife = tostring(it.rarity or ""):upper() ~= "UNIQUE"
							and ((it.base and it.base.subType == "Life") or tostring(it.baseName or it.name or ""):lower():find("life flask", 1, true) ~= nil)
						if isNonUniqueLife then
							hasNonUniqueLifeFlaskEquipped = true
						end
						if slotCtrl.active and rawLow:find("applies its effect constantly", 1, true) ~= nil then
							hasActiveConstantFlask = true
						end
					end
				end
			end
		end
		local hasReverieConstantLifeFlask = hasConstantNonUniqueLifeFlaskMod and hasNonUniqueLifeFlaskEquipped
		if hasReverieConstantLifeFlask then
			hasActiveConstantFlask = true
		end

		for k, v in pairs(origInput) do
			local skipConstantFlaskCond = (k == "conditionUsingFlask") and hasActiveConstantFlask
			if k ~= "customMods" and not keepSet[k] and not skipConstantFlaskCond and isSuspectConfigEntry(k, v, rawStats) then
				local meta = ctx.configMetaByVar[k]
				actions[#actions + 1] = {
					id = "config:" .. tostring(k),
					category = ENEMY_FAVORABLE_OVERRIDE_VARS[k] and "enemy_override" or ((meta and meta.section) or "config"),
					key = tostring(k),
					label = (meta and meta.label) or tostring(k),
					originalValue = v,
					sustainableValue = dkjson.null,
					apply = function()
						ctx.build.configTab.input[k] = nil
					end,
				}
			end
		end

		if not keepSet["flasks"] or not keepSet["charms"] then
			for _, slotCtrl in ipairs(build.itemsTab.orderedSlots or {}) do
				local sName = slotCtrl.slotName
				if slotCtrl.active and (slotCtrl.selItemId or 0) ~= 0 and not keepSet[sName] then
					local isFlask = sName:find("^Flask") ~= nil
					local isCharm = sName:find("^Charm") ~= nil
					if (isFlask and not keepSet["flasks"]) or (isCharm and not keepSet["charms"]) then
						local it = build.itemsTab.items[slotCtrl.selItemId]
						local rawIt = tostring((it and it.raw) or ""):lower()
						local isConstantSelfFlask = isFlask and rawIt:find("applies its effect constantly", 1, true) ~= nil
						local isNonUniqueLifeFlask = isFlask and it ~= nil
							and tostring(it.rarity or ""):upper() ~= "UNIQUE"
							and ((it.base and it.base.subType == "Life") or tostring(it.baseName or it.name or ""):lower():find("life flask", 1, true) ~= nil)
						local isConstantFlask = isConstantSelfFlask or (hasConstantNonUniqueLifeFlaskMod and isNonUniqueLifeFlask)
						if not isConstantFlask then
							actions[#actions + 1] = {
								id = "slot:" .. sName,
								category = isFlask and "flask" or "charm",
								key = sName,
								label = sName .. ": " .. tostring((it and it.name) or "Active"),
								originalValue = true,
								sustainableValue = false,
								apply = function()
									ctx.build.itemsTab.slots[sName].active = false
								end,
							}
						end
					end
				end
			end
		end

		return actions, hasReverieConstantLifeFlask
	end

	local function withDewateredBuild(opts, fn)
		local build = ctx.build
		local keepSet = {}
		for _, k in ipairs((opts and opts.keep) or {}) do
			keepSet[tostring(k)] = true
		end
		local enforcePinnacle = (opts == nil or opts.pinnacleBoss ~= false)
		local state = captureDewaterState(build)
		local rawStats = extractStatsTable()
		local ok, res = pcall(function()
			local actions = collectDewaterActions(build, state.origInput, rawStats, keepSet, enforcePinnacle)
			for _, act in ipairs(actions) do
				act.apply()
			end
			ctx.build.configTab:BuildModList()
			return fn()
		end)
		state.restore(false)
		if not ok then
			error(res, 0)
		end
		return res
	end

	methods.audit_build = function(params)
		local slotName = ctx.normalizeSlotName(params, "slot")
		local slotEntry = ctx.ensureSlot(slotName, false)
		local build = ctx.build
		local applyDewater = (params and params.apply) == true

		local keepSet = {}
		for _, k in ipairs((params and params.keep) or {}) do
			keepSet[tostring(k)] = true
		end
		local enforcePinnacle = (params == nil or params.pinnacleBoss ~= false)
		local origPacked = applyDewater and ctx.packXml(ctx.saveEngineToXML()) or nil

		local dewaterState = captureDewaterState(build)
		local origInput = dewaterState.origInput
		local resetStateTablesOnly = dewaterState.resetTables
		local restoreOriginalState = dewaterState.restore

		local rawStats = extractStatsTable()
		local unparsed = unparsedBuildModifiers()
		local rawEffDps = rawStats.EffectiveDPS
		local rawEhp = rawStats.TotalEHP

		local auditOk, auditResult = pcall(function()
			local actions, hasReverieConstantLifeFlask = collectDewaterActions(
				build, origInput, rawStats, keepSet, enforcePinnacle
			)

			-- Evaluate marginal impact of each active culprit via single CALCULATOR pass (no OnFrame!)
			local culprits = {}
			for _, act in ipairs(actions) do
				checkParentAlive()
				resetStateTablesOnly()
				act.apply()
				ctx.build.configTab:BuildModList()
				local stepStats = evalCalculatorBuildStats()
				local stepDps = stepStats.EffectiveDPS
				local stepEhp = stepStats.TotalEHP
				local dpsDropPct = rawEffDps > 0 and ((rawEffDps - stepDps) / rawEffDps * 100.0) or 0.0
				local dpsInflationPct = stepDps > 0 and ((rawEffDps - stepDps) / stepDps * 100.0) or (rawEffDps > 0 and 100.0 or 0.0)
				local ehpDropPct = rawEhp > 0 and ((rawEhp - stepEhp) / rawEhp * 100.0) or 0.0
				local ehpInflationPct = stepEhp > 0 and ((rawEhp - stepEhp) / stepEhp * 100.0) or (rawEhp > 0 and 100.0 or 0.0)

				culprits[#culprits + 1] = {
					id = act.id,
					category = act.category,
					key = act.key,
					label = act.label,
					originalValue = act.originalValue,
					sustainableValue = act.sustainableValue,
					dpsWithout = stepDps,
					ehpWithout = stepEhp,
					dpsDropPct = dpsDropPct,
					dpsInflationPct = dpsInflationPct,
					ehpDropPct = ehpDropPct,
					ehpInflationPct = ehpInflationPct,
				}
			end

			table.sort(culprits, function(a, b)
				local ma = math.max(math.abs(a.dpsInflationPct), math.abs(a.ehpInflationPct))
				local mb = math.max(math.abs(b.dpsInflationPct), math.abs(b.ehpInflationPct))
				if ma == mb then return a.id < b.id end
				return ma > mb
			end)

			-- Apply ALL dewatering actions together for true sustainable Pinnacle Boss stats
			checkParentAlive()
			resetStateTablesOnly()
			for _, act in ipairs(actions) do
				act.apply()
			end
			ctx.build.configTab:BuildModList()
			local sustainableStats
			if applyDewater then
				ctx.refreshBuild()
				sustainableStats = extractStatsTable()
			else
				sustainableStats = evalCalculatorBuildStats()
			end

			-- Evaluate alternate Weapon Set (Weapon Swap safety check) when swap weapons or passives exist
			local curBuild = ctx.build
			local weaponSwap = computeWeaponSwapInfo(sustainableStats)

			local comboDiagnostics = {
				verglasActive = false,
				maxIceCrystalLife = 0,
				iceCrystalSkill = dkjson.null,
				verglasExtraColdPct = 0,
				mirrorOfRefractionActive = false,
				higherDpsGroups = {},
			}
			pcall(function()
				local groups = (curBuild.skillsTab and curBuild.skillsTab.socketGroupList) or {}
				local origMainSG = curBuild.mainSocketGroup
				local origCalcsSG = curBuild.calcsTab and curBuild.calcsTab.input and curBuild.calcsTab.input.skill_number or origMainSG
				local curMainGroup = groups[origMainSG]
				if curMainGroup and curMainGroup.gemList then
					for _, g in ipairs(curMainGroup.gemList) do
						if g.enabled and (g.skillId == "SupportVerglasPlayer" or g.nameSpec == "Verglas") then
							comboDiagnostics.verglasActive = true
						end
					end
				end
				for gIdx, sg in ipairs(groups) do
					if sg.enabled and sg.gemList and #sg.gemList > 0 then
						local hasMirror, hasIceCrystal, activeGem = false, false, nil
						for _, g in ipairs(sg.gemList) do
							if g.enabled then
								if g.skillId == "MirrorOfRefractionPlayer" or g.nameSpec == "Mirror of Refraction" then
									hasMirror = true
								end
								local sk = g.skillId and data.skills and data.skills[g.skillId]
								if sk and not sk.support then
									if not activeGem and not (sk.skillTypes and (sk.skillTypes[SkillType.Meta] or sk.skillTypes[SkillType.SummonTotem])) then
										activeGem = { gem = g, skill = sk }
									end
									if sk.skillTypes and sk.skillTypes[SkillType.IceCrystal] then
										hasIceCrystal = true
									end
								end
							end
						end
						if hasMirror then
							comboDiagnostics.mirrorOfRefractionActive = true
						end
						local isNonDamageBuff = activeGem and activeGem.skill.skillTypes and (
							activeGem.skill.skillTypes[SkillType.Aura]
							or activeGem.skill.skillTypes[SkillType.Herald]
							or activeGem.skill.skillTypes[SkillType.Buff]
							or activeGem.skill.skillTypes[SkillType.Hex]
							or activeGem.skill.skillTypes[SkillType.Mark]
							or activeGem.skill.skillTypes[SkillType.Warcry]
						)
						local isDefaultAttack = (sg.source == "Default Attack" or sg.source == "Thorns")
						if gIdx ~= origMainSG and not isDefaultAttack and (hasIceCrystal or (activeGem and not isNonDamageBuff)) then
							curBuild.mainSocketGroup = gIdx
							if curBuild.calcsTab and curBuild.calcsTab.input then
								curBuild.calcsTab.input.skill_number = gIdx
							end
							local gStats = evalCalculatorBuildStats()
							local icl = safeNum(gStats.IceCrystalLife, 0)
							if icl > comboDiagnostics.maxIceCrystalLife then
								comboDiagnostics.maxIceCrystalLife = icl
								comboDiagnostics.iceCrystalSkill = tostring(gStats.CalculatedSkillName or (activeGem and activeGem.gem.nameSpec) or "Frost Wall")
							end
							local gDps = safeNum(gStats.EffectiveDPS, 0)
							local baseSustDps = safeNum(sustainableStats.EffectiveDPS, 0)
							if gDps >= 20000 and gDps > math.max(baseSustDps * 2.5, baseSustDps + 25000) then
								comboDiagnostics.higherDpsGroups[#comboDiagnostics.higherDpsGroups + 1] = {
									groupIndex = gIdx,
									skillName = tostring(gStats.CalculatedSkillName or (activeGem and activeGem.gem.nameSpec) or ("Group #" .. tostring(gIdx))),
									sustainableDps = gDps,
								}
							end
						end
					end
				end
				curBuild.mainSocketGroup = origMainSG
				if curBuild.calcsTab and curBuild.calcsTab.input then
					curBuild.calcsTab.input.skill_number = origCalcsSG
				end
				if comboDiagnostics.verglasActive and comboDiagnostics.maxIceCrystalLife > 0 then
					comboDiagnostics.verglasExtraColdPct = math.floor(comboDiagnostics.maxIceCrystalLife / 2000)
				end
				table.sort(comboDiagnostics.higherDpsGroups, function(a, b)
					return a.sustainableDps > b.sustainableDps
				end)
			end)

			local activeSkillTelemetry = nil
			local buffProvenance = {}
			pcall(function()
				local env = curBuild.calcsTab.calcs.buildOutput(curBuild, "CALCULATOR")
				local out = env and env.player and env.player.output or {}
				local ms = env and env.player and env.player.mainSkill or nil
				local ge = ms and ms.activeEffect and ms.activeEffect.grantedEffect or nil
				local parts = {}
				local groups = (curBuild.skillsTab and curBuild.skillsTab.socketGroupList) or {}
				local mainGroup = groups[curBuild.mainSocketGroup]
				if ge and type(ge.statSets) == "table" and #ge.statSets >= 1 and mainGroup then
					local origPart = mainGroup.mainActiveSkillCalcs
					for pIdx, sSet in ipairs(ge.statSets) do
						mainGroup.mainActiveSkillCalcs = pIdx
						local pEnv = curBuild.calcsTab.calcs.buildOutput(curBuild, "CALCULATOR")
						local pOut = pEnv and pEnv.player and pEnv.player.output or {}
						parts[#parts + 1] = {
							partIndex = pIdx,
							label = tostring(sSet.label or ge.name or ("Part " .. tostring(pIdx))),
							combinedDps = safeNum(pOut.CombinedDPS, safeNum(pOut.TotalDPS, 0)),
							averageDamage = safeNum(pOut.AverageDamage, 0),
							speed = safeNum(pOut.Speed, 0),
							hitChance = safeNum(pOut.HitChance, 100),
						}
					end
					mainGroup.mainActiveSkillCalcs = origPart
				end
				local trigBy = ms and ms.triggeredBy and ms.triggeredBy.grantedEffect and ms.triggeredBy.grantedEffect.name or dkjson.null
				activeSkillTelemetry = {
					skillName = tostring((ge and ge.name) or sustainableStats.CalculatedSkillName or ""),
					totemLimit = math.floor(safeNum(out.ActiveTotemLimit, 0)),
					triggeredBy = trigBy,
					triggerRateCap = safeNum(out.TriggerRateCap, 0),
					skillTriggerRate = safeNum(out.SkillTriggerRate, 0),
					parts = parts,
				}

				local function addProv(bucket, label)
					buffProvenance[bucket] = buffProvenance[bucket] or {}
					for _, ex in ipairs(buffProvenance[bucket]) do
						if ex == label then return end
					end
					table.insert(buffProvenance[bucket], label)
				end
				if env and env.modDB then
					for _, m in ipairs(env.modDB.mods["Condition:CanGainRage"] or {}) do
						addProv("Rage", tostring(m.source or "ModDB:CanGainRage"))
					end
					for _, m in ipairs(env.modDB.mods["RageRegen"] or {}) do
						addProv("Rage", tostring(m.source or "ModDB:RageRegen"))
					end
					for _, m in ipairs(env.modDB.mods["RageOnHit"] or {}) do
						addProv("Rage", tostring(m.source or "ModDB:RageOnHit"))
					end
					for _, m in ipairs(env.modDB.mods["MinimumRage"] or {}) do
						addProv("Rage", tostring(m.source or "ModDB:MinimumRage"))
					end
					for _, m in ipairs(env.modDB.mods["PowerChargeOnCrit"] or {}) do
						addProv("PowerCharges", tostring(m.source or "ModDB:PowerChargeOnCrit"))
					end
				end
				for gIdx, sg in ipairs(groups) do
					if sg.enabled ~= false and sg.gemList then
						local sSlot = tostring(sg.slot or "")
						local setLbl = "Both"
						if sSlot == "Weapon 1 Swap" or sSlot == "Weapon 2 Swap" or (sg.set1 == false and sg.set2 ~= false) then
							setLbl = "Set 2"
						elseif sSlot == "Weapon 1" or sSlot == "Weapon 2" or (sg.set2 == false and sg.set1 ~= false) then
							setLbl = "Set 1"
						end
						for _, g in ipairs(sg.gemList) do
							if g.enabled ~= false and g.nameSpec then
								local nm = tostring(g.nameSpec)
								local tag = nm .. " (Group #" .. tostring(gIdx) .. ", " .. setLbl .. ")"
								if nm == "Malice" or nm == "Eye of Winter" or nm == "Effigy of Cruelty" then
									addProv("CriticalWeakness", tag)
								elseif nm == "Combat Frenzy" or nm == "Sniper's Mark" then
									addProv("FrenzyCharges", tag)
								elseif nm == "Profane Ritual" or nm == "Lingering Illusion" then
									addProv("PowerCharges", tag)
								elseif nm:find("^Font of Rage") or nm:find("^Rage") or nm == "Eternal Rage" or nm == "Berserk" then
									addProv("Rage", tag)
								elseif nm == "Frost Bomb" or nm == "Conductivity" or nm == "Hypothermia" or nm == "Flammability" then
									addProv("Exposure", tag)
								end
							end
						end
					end
				end
			end)

			local hasHeadhunter = false
			pcall(function()
				local beltSlot = curBuild.itemsTab and curBuild.itemsTab.slots and curBuild.itemsTab.slots["Belt"]
				local beltItem = beltSlot and (beltSlot.selItemId or 0) ~= 0 and curBuild.itemsTab.items[beltSlot.selItemId]
				if beltItem and tostring(beltItem.title or beltItem.name or ""):lower():find("headhunter", 1, true) then
					hasHeadhunter = true
				end
			end)

			return {
				sustainableStats = sustainableStats,
				boss = curBuild.configTab.input.enemyIsBoss or "None",
				weaponSwap = weaponSwap,
				comboDiagnostics = comboDiagnostics,
				activeSkillTelemetry = activeSkillTelemetry,
				buffProvenance = buffProvenance,
				hasHeadhunter = hasHeadhunter,
				hasReverieConstantLifeFlask = hasReverieConstantLifeFlask,
				culprits = culprits,
				checkedLevers = #actions,
			}
		end)

		if not auditOk then
			restoreOriginalState(false)
			collectgarbage("collect")
			error("audit_build failed: " .. tostring(auditResult), 0)
		end

		local restoredVerified = true
		if applyDewater then
			if origPacked then
				table.insert(slotEntry.undoStack, origPacked)
				if #slotEntry.undoStack > ctx.MAX_HISTORY then
					table.remove(slotEntry.undoStack, 1)
				end
				slotEntry.redoStack = {}
			end
			slotEntry.rev = (slotEntry.rev or 1) + 1
			ctx.setSlotXml(slotEntry, ctx.saveEngineToXML())
		else
			restoreOriginalState(false)
			local restoredStats = extractStatsTable()
			restoredVerified = (math.abs(restoredStats.EffectiveDPS - rawStats.EffectiveDPS) < 1e-3)
				and (math.abs(restoredStats.TotalEHP - rawStats.TotalEHP) < 1e-3)
		end
		collectgarbage("collect")

		local sustDps = auditResult.sustainableStats.EffectiveDPS
		local sustEhp = auditResult.sustainableStats.TotalEHP
		local totalDpsInflationPct = sustDps > 0 and ((rawEffDps - sustDps) / sustDps * 100.0) or 0.0
		local totalEhpInflationPct = sustEhp > 0 and ((rawEhp - sustEhp) / sustEhp * 100.0) or 0.0

		local _, unselectedQuestRewards = extractQuestRewardsInfo()

		return {
			slot = slotName,
			applied = applyDewater,
			character = extractCharacterInfo(),
			skills = ctx.extractSkillsInfo(),
			tree = extractTreeInfo(),
			items = extractItemsInfo(false),
			unselectedQuestRewards = unselectedQuestRewards,
			rawStats = rawStats,
			configuredBoss = origInput.enemyIsBoss or "None",
			auditedBoss = auditResult.boss,
			sustainableStats = auditResult.sustainableStats,
			weaponSwap = auditResult.weaponSwap,
			comboDiagnostics = auditResult.comboDiagnostics,
			activeSkillTelemetry = auditResult.activeSkillTelemetry,
			buffProvenance = auditResult.buffProvenance,
			hasHeadhunter = auditResult.hasHeadhunter,
			hasReverieConstantLifeFlask = auditResult.hasReverieConstantLifeFlask,
			totalDpsInflationPct = totalDpsInflationPct,
			totalEhpInflationPct = totalEhpInflationPct,
			checkedLevers = auditResult.checkedLevers,
			unparsedModifiers = unparsed,
			culprits = auditResult.culprits,
			restoredVerified = restoredVerified,
		}
	end

	ctx.CORE_STAT_KEYS = CORE_STAT_KEYS
	ctx.extractStatsTable = extractStatsTable
	ctx.extractCharacterInfo = extractCharacterInfo
	ctx.extractTreeInfo = extractTreeInfo
	ctx.extractItemsInfo = extractItemsInfo
	ctx.extractQuestRewardsInfo = extractQuestRewardsInfo
	ctx.extractConfigInfo = extractConfigInfo
	ctx.unparsedBuildModifiers = unparsedBuildModifiers
	ctx.evalCalculatorBuildStats = evalCalculatorBuildStats
	ctx.withDewateredBuild = withDewateredBuild
end
