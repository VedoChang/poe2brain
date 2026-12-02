-- SPDX-License-Identifier: GPL-3.0-only
-- Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
-- modules/rpc.lua
-- JSON-RPC 2.0 stdin/stdout dispatch loop with POSIX poll + getppid orphan guard,
-- plus ping, call_batch, and shutdown control methods.

return function(ctx)
	local ffi = ctx.ffi
	local dkjson = ctx.dkjson
	local stdout = ctx.stdout
	local stderr = ctx.stderr
	local methods = ctx.methods
	local checkParentAlive = ctx.checkParentAlive
	local writeFrame = ctx.writeFrame

	methods.ping = function()
		local slotNames = {}
		for k, _ in pairs(ctx.slots) do slotNames[#slotNames + 1] = k end
		table.sort(slotNames)
		return {
			ok = true,
			bridgeVersion = "0.1.0",
			luajitVersion = jit and jit.version or _VERSION,
			zlibVersion = ctx.zlibVer,
			treeVersion = latestTreeVersion,
			bootSeconds = ctx.bootSeconds,
			activeSlot = ctx.activeSlot,
			slots = slotNames,
		}
	end

	methods.call_batch = function(params)
		if not params or type(params.calls) ~= "table" then
			error("params.calls (array of {method, params}) is required", 0)
		end
		local out = {}
		for i, call in ipairs(params.calls) do
			checkParentAlive()
			local mName = call and call.method
			local fn = mName and methods[mName]
			if not fn or mName == "call_batch" then
				out[i] = { ok = false, method = mName or dkjson.null, error = "Unknown or disallowed batch method: " .. tostring(mName) }
			else
				local okC, resOrErr = pcall(fn, call.params or {})
				checkParentAlive()
				if okC then
					out[i] = { ok = true, method = mName, result = resOrErr }
				else
					out[i] = { ok = false, method = mName, error = tostring(resOrErr) }
				end
			end
		end
		return { results = out }
	end

	methods.shutdown = function()
		ctx.shouldExit = true
		return { ok = true }
	end

	local stdinPendingBuf = ""
	local stdinEof = false
	local stdinPollFd = (ffi.os ~= "Windows") and ffi.new("struct pob2_pollfd[1]") or nil
	local stdinReadBuf = (ffi.os ~= "Windows") and ffi.new("uint8_t[65536]") or nil

	local function readStdinLine()
		if ffi.os == "Windows" then
			return io.read("*l")
		end
		while true do
			local nlPos = stdinPendingBuf:find("\n", 1, true)
			if nlPos then
				local line = stdinPendingBuf:sub(1, nlPos - 1)
				if line:sub(-1) == "\r" then
					line = line:sub(1, -2)
				end
				stdinPendingBuf = stdinPendingBuf:sub(nlPos + 1)
				return line
			end
			if stdinEof then
				if stdinPendingBuf ~= "" then
					local tail = stdinPendingBuf
					stdinPendingBuf = ""
					return tail
				end
				return nil
			end

			checkParentAlive()
			stdinPollFd[0].fd = 0
			stdinPollFd[0].events = 1 -- POLLIN
			stdinPollFd[0].revents = 0
			local rc = ffi.C.poll(stdinPollFd, 1, 250)
			checkParentAlive()

			if rc > 0 then
				local n = tonumber(ffi.C.read(0, stdinReadBuf, 65536)) or -1
				if n == 0 then
					stdinEof = true
				elseif n > 0 then
					stdinPendingBuf = stdinPendingBuf .. ffi.string(stdinReadBuf, n)
				else
					local errNo = ffi.errno()
					if errNo ~= 4 and errNo ~= 11 and errNo ~= 35 then
						stdinEof = true
					end
				end
			elseif rc < 0 then
				if ffi.errno() ~= 4 then
					stdinEof = true
				end
			end
		end
	end

	local function runRpcLoop()
		-- Optional startup banner if POB2_READY_BANNER=1 is set
		if os.getenv("POB2_READY_BANNER") == "1" then
			writeFrame({
				jsonrpc = "2.0",
				method = "bridge.ready",
				params = methods.ping(),
			})
		end

		while not ctx.shouldExit do
			checkParentAlive()
			local line = readStdinLine()
			if line == nil then
				stdout:flush()
				stderr:flush()
				os.exit(0)
			end
			checkParentAlive()
			local trimmed = line:match("^%s*(.-)%s*$")
			if trimmed ~= "" then
				local req, _, decErr = dkjson.decode(trimmed)
				if type(req) ~= "table" then
					writeFrame({
						jsonrpc = "2.0",
						id = dkjson.null,
						error = { code = -32700, message = "Parse error: " .. tostring(decErr or "invalid JSON") },
					})
				else
					local reqId = req.id
					if reqId == nil then reqId = dkjson.null end
					local methodName = req.method
					local fn = type(methodName) == "string" and methods[methodName] or nil
					if not fn then
						writeFrame({
							jsonrpc = "2.0",
							id = reqId,
							error = { code = -32601, message = "Method not found: " .. tostring(methodName) },
						})
					else
						local okCall, resOrErr = pcall(fn, req.params or {})
						checkParentAlive()
						if okCall then
							writeFrame({
								jsonrpc = "2.0",
								id = reqId,
								result = resOrErr,
							})
						else
							writeFrame({
								jsonrpc = "2.0",
								id = reqId,
								error = { code = -32000, message = tostring(resOrErr) },
							})
						end
					end
				end
			end
		end

		stdout:flush()
		stderr:flush()
		os.exit(0)
	end

	ctx.runRpcLoop = runRpcLoop
end
