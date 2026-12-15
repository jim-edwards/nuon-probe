-- Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
--
-- Runs the probe's MPE tests on MAME's n501 machine, the way the probe runs
-- them on the player (probe/src/mpe.c): stop the MPE, clear its data RAM,
-- leave the dump parameters, copy the test to instruction RAM, start it
-- there, then wait for DONE_MAGIC or for the MPE to stop.
--
-- NUON_BENCH_DATA names a Lua file returning the tests (mamebench.py
-- writes it); NUON_BENCH_OUT the file for the results, one line a test:
--   bench <name> ok <values...>
--   bench <name> fault <excepsrc> <pcexec>
--   bench <name> timeout
-- all in hex.

local DTRAM = 0x20100000
local IRAM = 0x20300000
local DUMP_PARAMS = 0x20100F00
local DONE_ADDR = 0x20100FFC
local DONE_MAGIC = 0x444F4E45
local MPECTL = 0x20500000
local EXCEPSRC = 0x20500010
local EXCEPCLR = 0x20500020
local PCEXEC = 0x20500070
local MPE_GO = 0x2
local MPE_GO_CLR = 0x1

-- in SDRAM on the Main Bus: a 2 MB dump buffer, then the pixel buffer
local DUMP_PARAMS_VALUES = { 0x40200000, 0x200000, 0x40400000, 0 }

local tests = dofile(os.getenv("NUON_BENCH_DATA"))
local out = assert(io.open(os.getenv("NUON_BENCH_OUT"), "w"))

local function space(m)
	return manager.machine.devices[":nuon:mpe" .. m].spaces["program"]
end

local function stop_all()
	for m = 0, 3 do
		space(m):write_u32(MPECTL, MPE_GO_CLR)
	end
end

local function start(t)
	local s = space(t.mpe)
	s:write_u32(EXCEPCLR, 0xFFFFFFFF)
	for a = 0, 0xFFC, 4 do
		s:write_u32(DTRAM + a, 0)
	end
	for i, v in ipairs(DUMP_PARAMS_VALUES) do
		s:write_u32(DUMP_PARAMS + (i - 1) * 4, v)
	end
	local code = t.code .. string.rep("0", (8 - #t.code % 8) % 8)
	for i = 1, #code, 8 do
		s:write_u32(IRAM + (i - 1) // 2, tonumber(code:sub(i, i + 7), 16))
	end
	s:write_u32(PCEXEC, IRAM)
	s:write_u32(MPECTL, MPE_GO)
end

local function run(t)
	local s = space(t.mpe)
	start(t)
	local waited = 0
	while true do
		emu.wait(0.001)
		waited = waited + 1
		if s:read_u32(DONE_ADDR) == DONE_MAGIC then
			local vals = {}
			for i = 0, t.nvalues - 1 do
				vals[#vals + 1] = string.format("%x", s:read_u32(DTRAM + i * 4))
			end
			s:write_u32(MPECTL, MPE_GO_CLR)
			return "ok " .. table.concat(vals, " ")
		end
		local halted = (s:read_u32(MPECTL) & MPE_GO) == 0
		if halted or waited >= t.timeout_ms then
			s:write_u32(MPECTL, MPE_GO_CLR)
			local excepsrc = s:read_u32(EXCEPSRC)
			if excepsrc ~= 0 then
				return string.format("fault %x %x", excepsrc, s:read_u32(PCEXEC))
			end
			return "timeout"
		end
	end
end

local function main()
	stop_all()
	for _, t in ipairs(tests) do
		local result = run(t)
		out:write("bench " .. t.name .. " " .. result:gsub(" $", "") .. "\n")
		out:flush()
	end
	out:write(string.format("done %.3f s emulated\n", manager.machine.time:as_double()))
	out:close()
	manager.machine:exit()
end

local co = coroutine.create(function()
	local ok, err = pcall(main)
	if not ok then
		out:write("error " .. tostring(err) .. "\n")
		out:close()
		manager.machine:exit()
	end
end)
coroutine.resume(co)
