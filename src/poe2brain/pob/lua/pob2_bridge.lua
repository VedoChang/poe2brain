-- SPDX-License-Identifier: GPL-3.0-only
-- Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
-- pob2_bridge.lua
-- Persistent headless PathOfBuilding-PoE2 JSON-RPC 2.0 bridge bootstrap & module orchestrator.

local stdout = io.stdout
local stderr = io.stderr

local function logStderr(...)
	local n = select("#", ...)
	local parts = {}
	for i = 1, n do
		parts[i] = tostring((select(i, ...)))
	end
	stderr:write(table.concat(parts, "\t"), "\n")
	stderr:flush()
end

-- Reserve stdout strictly for newline-delimited JSON-RPC frames.
_G.print = logStderr

-- Tune LuaJIT GC aggressively BEFORE loading PoB2 TreeData / ModCache so dead startup
-- parse tables are collected incrementally instead of inflating the OS heap watermark.
collectgarbage("setpause", 110)
collectgarbage("setstepmul", 300)

local ffi = require("ffi")

if ffi.os == "Windows" then
	ffi.cdef[[
int _chdir(const char *path);
char *_getcwd(char *buffer, int maxlen);
void *OpenProcess(uint32_t dwDesiredAccess, int bInheritHandle, uint32_t dwProcessId);
uint32_t WaitForSingleObject(void *hHandle, uint32_t dwMilliseconds);
int CloseHandle(void *hObject);
]]
else
	ffi.cdef[[
int chdir(const char *path);
char *getcwd(char *buf, size_t size);
int getppid(void);

struct pob2_pollfd {
	int   fd;
	short events;
	short revents;
};
int poll(struct pob2_pollfd *fds, unsigned int nfds, int timeout);
long read(int fd, void *buf, size_t count);
]]
end

ffi.cdef[[
typedef struct pob2_z_stream_s {
	const uint8_t *next_in;
	unsigned int   avail_in;
	unsigned long  total_in;
	uint8_t       *next_out;
	unsigned int   avail_out;
	unsigned long  total_out;
	const char    *msg;
	void          *state;
	void          *zalloc;
	void          *zfree;
	void          *opaque;
	int            data_type;
	unsigned long  adler;
	unsigned long  reserved;
} pob2_z_stream;

int deflateInit2_(pob2_z_stream *strm, int level, int method, int windowBits, int memLevel, int strategy, const char *version, int stream_size);
int deflate(pob2_z_stream *strm, int flush);
int deflateEnd(pob2_z_stream *strm);
int inflateInit2_(pob2_z_stream *strm, int windowBits, const char *version, int stream_size);
int inflate(pob2_z_stream *strm, int flush);
int inflateEnd(pob2_z_stream *strm);
const char *zlibVersion(void);
]]

-- Resolve absolute directory containing pob2_bridge.lua BEFORE changing CWD into POB2_SRC_DIR,
-- normalizing Windows and POSIX path separators so module loading works identically everywhere.
local function getCurrentDir()
	local buf = ffi.new("char[4096]")
	local res = (ffi.os == "Windows") and ffi.C._getcwd(buf, 4096) or ffi.C.getcwd(buf, 4096)
	if res ~= nil then
		return (ffi.string(res):gsub("\\", "/"))
	end
	return "."
end

local function resolveBridgeDir()
	local src = debug.getinfo(1, "S").source or ""
	if src:sub(1, 1) == "@" then
		src = src:sub(2)
	end
	src = src:gsub("\\", "/")
	local dir = src:match("^(.*)/[^/]+$")
	if dir == nil then
		dir = getCurrentDir()
	elseif dir == "" then
		dir = "/"
	elseif dir:match("^%a:$") then
		dir = dir .. "/"
	else
		local isAbs = (dir:sub(1, 1) == "/") or (dir:match("^%a:/") ~= nil)
		if not isAbs then
			local cwd = getCurrentDir():gsub("/+$", "")
			dir = cwd .. "/" .. dir:gsub("^%./", "")
		end
	end
	if #dir > 1 and not dir:match("^%a:/$") then
		dir = dir:gsub("/+$", "")
	end
	return dir
end

local bridgeDir = resolveBridgeDir()
local bridgeDirSep = (bridgeDir:sub(-1) == "/") and "" or "/"

local checkParentAlive
if ffi.os == "Windows" then
	local parentHandle = nil
	local envPpid = tonumber(os.getenv("POE2BRAIN_PARENT_PID") or "")
	if envPpid and envPpid > 0 then
		local okK, k32 = pcall(ffi.load, "kernel32")
		if okK and k32 then
			local h = k32.OpenProcess(0x00100000, 0, envPpid) -- SYNCHRONIZE
			if h ~= nil then
				parentHandle = { k32 = k32, handle = h }
			end
		end
	end
	checkParentAlive = function()
		if parentHandle ~= nil then
			-- WAIT_TIMEOUT = 0x00000102; any other return means parent exited
			if parentHandle.k32.WaitForSingleObject(parentHandle.handle, 0) ~= 0x00000102 then
				os.exit(0)
			end
		end
	end
else
	local INITIAL_PPID = ffi.C.getppid()
	checkParentAlive = function()
		local curPpid = ffi.C.getppid()
		if curPpid ~= INITIAL_PPID or (INITIAL_PPID > 1 and curPpid <= 1) then
			os.exit(0)
		end
	end
end

-- Allow passing PoB2 src directory via POB2_SRC_DIR or arg[1] if CWD is elsewhere.
local pobSrcDir = os.getenv("POB2_SRC_DIR") or (arg and arg[1])
if pobSrcDir and pobSrcDir ~= "" then
	local rc = (ffi.os == "Windows") and ffi.C._chdir(pobSrcDir) or ffi.C.chdir(pobSrcDir)
	if rc ~= 0 then
		stderr:write("[pob2_bridge] Failed to chdir to POB2_SRC_DIR: " .. tostring(pobSrcDir) .. "\n")
		os.exit(1)
	end
end

package.path = "../runtime/lua/?.lua;../runtime/lua/?/init.lua;" .. package.path

-- Ensure utf8 global is populated (luautf8 C module).
if type(_G.utf8) ~= "table" then
	local okU, utf8Mod = pcall(require, "lua-utf8")
	if not okU then
		okU, utf8Mod = pcall(require, "utf8")
	end
	if okU and type(utf8Mod) == "table" then
		_G.utf8 = utf8Mod
	else
		stderr:write("[pob2_bridge] Missing lua-utf8 C module in LUA_CPATH\n")
		os.exit(1)
	end
end

local dkjson = require("dkjson")

local ctx = {
	stdout = stdout,
	stderr = stderr,
	ffi = ffi,
	dkjson = dkjson,
	logStderr = logStderr,
	checkParentAlive = checkParentAlive,
	bridgeDir = bridgeDir,
	methods = {},
	MAX_HISTORY = 5,
	slots = {},
	activeSlot = "main",
	shouldExit = false,
}

local function loadBridgeModule(name)
	local path = bridgeDir .. bridgeDirSep .. "modules/" .. name .. ".lua"
	assert(loadfile(path))()(ctx)
end

-- Load zlib/deflate/inflate + core utilities before booting PoB2 headless.
loadBridgeModule("helpers")

-- Boot PathOfBuilding-PoE2 headless environment.
-- Note: HeadlessWrapper.lua executes _SimpleGraphic.def.lua, which defines no-op Deflate/Inflate,
-- so we pre-load _SimpleGraphic.def.lua, override Deflate/Inflate BEFORE Launch.lua runs OnInit,
-- and leave continuousIntegrationMode false so ModCache.lua loads normally!
local bootT0 = os.clock()
local bootOk, bootErr = pcall(function()
	dofile("_SimpleGraphic.def.lua")
	function GetVirtualScreenSize()
		return 1920, 1080
	end
	_G.Deflate = function(d, isGzip)
		local ok, res = pcall(ctx.realDeflate, d, isGzip)
		if ok then return res end
		logStderr("[pob2_bridge] Deflate error:", res)
		return nil, tostring(res)
	end
	_G.Inflate = function(d)
		local ok, res = pcall(ctx.realInflate, d)
		if ok then return res end
		logStderr("[pob2_bridge] Inflate error:", res)
		return nil, tostring(res)
	end

	__callbackTable__ = {}
	function runCallback(name, ...)
		if __callbackTable__[name] then
			return __callbackTable__[name](...)
		elseif __mainObject__ and __mainObject__[name] then
			return __mainObject__[name](__mainObject__, ...)
		end
	end

	local origRequire = require
	function require(name)
		if name == "lcurl.safe" then
			return nil
		end
		return origRequire(name)
	end

	checkParentAlive()
	dofile("Launch.lua")
	__mainObject__.continuousIntegrationMode = false
	runCallback("OnInit")
	runCallback("OnFrame")
	if __mainObject__.promptMsg then
		error("PoB2 startup promptMsg: " .. tostring(__mainObject__.promptMsg), 0)
	end
	checkParentAlive()
end)

if not bootOk then
	stderr:write("[pob2_bridge] Boot failed: " .. tostring(bootErr) .. "\n")
	os.exit(1)
end

ctx.bootSeconds = os.clock() - bootT0
local mainObj = __mainObject__.main
mainObj.disableDevAutoSave = true

-- Cancel PoB2's background GUI dropdown coroutine (`LoadItems`) and release unused
-- Unique/Rare GUI template catalogs so subsequent OnFrame calls never parse ~1,500
-- Item instances into memory.
if mainObj.onFrameFuncs then
	mainObj.onFrameFuncs["LoadItems"] = nil
	mainObj.onFrameFuncs["FirstFrame"] = nil
end
if mainObj.uniqueDB then
	if mainObj.uniqueDB.list then wipeTable(mainObj.uniqueDB.list) end
	mainObj.uniqueDB.loading = nil
end
if mainObj.rareDB then
	if mainObj.rareDB.list then wipeTable(mainObj.rareDB.list) end
	mainObj.rareDB.loading = nil
end
if data then
	data.uniques = {}
	data.rares = {}
end
collectgarbage("collect")
collectgarbage("collect")

ctx.mainObj = mainObj
ctx.build = mainObj.modes["BUILD"]
ctx.data = data
ctx.common = common
ctx.base64 = require("base64")
ctx.BuildExportPoE2 = require("Modules.BuildExportPoE2")
ctx.tradeHelpers = LoadModule("Classes/TradeHelpers")

-- Build lookup of ConfigOptions metadata by var name.
local configOptionsList = LoadModule("Modules/ConfigOptions")
local configMetaByVar = {}
do
	local curSection = "General"
	for _, opt in ipairs(configOptionsList) do
		if opt.section then
			curSection = opt.section
		elseif opt.var then
			local cleanLabel = tostring(opt.label or opt.var):gsub("%^x%x%x%x%x%x%x", ""):gsub("%^%d", "")
			configMetaByVar[opt.var] = {
				var = opt.var,
				section = curSection,
				type = opt.type,
				label = cleanLabel,
				defaultState = opt.defaultState,
				defaultIndex = opt.defaultIndex,
				list = opt.list,
			}
		end
	end
end
configOptionsList = nil
ctx.configMetaByVar = configMetaByVar

-- Load feature modules in clean dependency order (zero global pollution).
loadBridgeModule("item_patches")
loadBridgeModule("skills_grants")
loadBridgeModule("stats")
loadBridgeModule("calcs")
loadBridgeModule("optimizers")
loadBridgeModule("what_if")
loadBridgeModule("rpc")

-- Initialize default "main" build slot after engine patches are installed.
ctx.resetEngineToNewBuild("main")
ctx.slots["main"] = {
	name = "main",
	packed = ctx.packXml(ctx.saveEngineToXML()),
	rev = 1,
	undoStack = {},
	redoStack = {},
}

ctx.runRpcLoop()
