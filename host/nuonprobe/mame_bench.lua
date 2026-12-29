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
local INTCLR = 0x205000E0
local INTCTL = 0x205000F0
local INTEN1 = 0x20500100
local COMMRECV3 = 0x2050081C
local DCACHECTL = 0x20500FF8
local ICACHECTL = 0x20500FFC
local EXCEPHALTEN = 0x20500030
local MPE_GO = 0x2
local MPE_GO_CLR = 0x1
-- vidCtrl as the probe's runner has it on the player (vidbus_on read
-- it): the main channel on
local MONITOR_VIDCTRL = 0x182
-- the video timing the BIOS sets (MAME's BIOS boot sets the same):
-- vidHlen, vidVlen, vidBlen, vidAline and vidAlen
local BIOS_VIDEO_TIMING = { [0x088] = 3432, [0x090] = 525, [0x100] = 536, [0x114] = 23, [0x118] = 239 }
-- The main channel's DMA registers 8 and 9 as the probe's runner sets
-- them up (read from MAME running the probe): a frame map 720 wide in
-- clusters, two map lines a field line, the 2-tap filter; register 9's
-- bits 10-7 are the pixel type.
local CHANNEL_COLUMNS, CHANNEL_FIELD = 8, 9
local PROBE_CHANNEL = { [CHANNEL_COLUMNS] = 0xF405A, [CHANNEL_FIELD] = 0x22CA07 }

-- the data file gives the dump parameters (dump buffer, its size, pixel
-- buffer, all in Main Bus SDRAM) and the tests
local data = dofile(os.getenv("NUON_BENCH_DATA"))
local tests = data.tests
local out = assert(io.open(os.getenv("NUON_BENCH_OUT"), "w"))

local function space(m)
	return manager.machine.devices[":nuon:mpe" .. m].spaces["program"]
end

local function stop_all()
	for m = 0, 3 do
		space(m):write_u32(MPECTL, MPE_GO_CLR)
		-- the BIOS has every exception halt the MPE
		space(m):write_u32(EXCEPHALTEN, 0xffffffff)
	end
	-- MPE 0's caches as the player's BIOS leaves them (run 12's config_mpe0)
	space(0):write_u32(DCACHECTL, 0x211)
	space(0):write_u32(ICACHECTL, 0x32)
	-- the display on, as on the player: MAME then takes the cache misses
	-- in the picture as the player has them, with SDRAM's open row closed
	-- by the display's fetches. vidCtrl is the VDG's register 0, the
	-- first of the Aries device's saved m_io.
	-- The picture is the runner's, of its pixel type (data.picture_type),
	-- which sets how often the display fetches.
	for name, index in pairs(manager.machine.devices[":nuon"].items) do
		if name:match("m_io$") then
			local item = emu.item(index)
			item:write(0, MONITOR_VIDCTRL)
			for reg, value in pairs(BIOS_VIDEO_TIMING) do
				item:write(reg, value)
			end
		elseif name:match("m_dmac_channel$") then
			local item = emu.item(index)
			for reg, value in pairs(PROBE_CHANNEL) do
				item:write(reg, value)
			end
			item:write(CHANNEL_FIELD, (PROBE_CHANNEL[CHANNEL_FIELD] & ~0x780) | (data.picture_type << 7))
			-- register 8's bits 15-13 are the vertical filter: 0, 2 or 7
			local filter = ({ [0] = 0, [2] = 2, [4] = 7 })[data.picture_filter]
			item:write(CHANNEL_COLUMNS, (PROBE_CHANNEL[CHANNEL_COLUMNS] & ~0xE000) | (filter << 13))
		end
	end
end

local function load(m, code)
	local s = space(m)
	-- leave the MPE clean, as the probe's runner does (quiet() in mpe.c):
	-- interrupts off, nothing pending, the receive buffer empty
	s:write_u32(INTEN1, 0)
	s:write_u32(INTCLR, 0xFFFFFFFF)
	s:write_u32(INTCTL, 0x88)
	s:write_u32(INTCTL, 0x11)
	s:read_u32(COMMRECV3)
	s:write_u32(EXCEPCLR, 0xFFFFFFFF)
	for a = 0, 0xFFC, 4 do
		s:write_u32(DTRAM + a, 0)
	end
	for i, v in ipairs(data.params) do
		s:write_u32(DUMP_PARAMS + (i - 1) * 4, v)
	end
	code = code .. string.rep("0", (8 - #code % 8) % 8)
	for i = 1, #code, 8 do
		s:write_u32(IRAM + (i - 1) // 2, tonumber(code:sub(i, i + 7), 16))
	end
end

local function start(t)
	local s = space(t.mpe)
	-- a partner MPE starts first and gets 2 ms to settle, as on the player
	if t.partner then
		load(t.partner.mpe, t.partner.code)
		space(t.partner.mpe):write_u32(PCEXEC, IRAM)
		space(t.partner.mpe):write_u32(MPECTL, MPE_GO)
		emu.wait(0.002)
	end
	load(t.mpe, t.code)
	-- the state the player was in when the test began, where it recorded it
	for _, w in ipairs(t.pre or {}) do
		s:write_u32(w[1], w[2])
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
			s:write_u32(MPECTL, MPE_GO_CLR)
			if t.partner then
				space(t.partner.mpe):write_u32(MPECTL, MPE_GO_CLR)
			end
			if t.kind == "dump" then
				-- the test leaves the byte count at RESULTS and the bytes in
				-- the dump buffer; the bench works out the CRC
				local bytes = s:read_u32(DTRAM) & ~3
				if bytes > data.params[2] then
					bytes = 0
				end
				local bus = manager.machine.devices[":nuon"].spaces["main_bus"]
				local hex = {}
				for a = 0, bytes - 4, 4 do
					hex[#hex + 1] = string.format("%08x", bus:read_u32(data.params[1] + a))
				end
				out:write("dump " .. t.name .. " " .. table.concat(hex) .. "\n")
				return string.format("ok %x", bytes)
			end
			local vals = {}
			for i = 0, t.nvalues - 1 do
				vals[#vals + 1] = string.format("%x", s:read_u32(DTRAM + i * 4))
			end
			return "ok " .. table.concat(vals, " ")
		end
		local halted = (s:read_u32(MPECTL) & MPE_GO) == 0
		if halted or waited >= t.timeout_ms then
			s:write_u32(MPECTL, MPE_GO_CLR)
			if t.partner then
				space(t.partner.mpe):write_u32(MPECTL, MPE_GO_CLR)
			end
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
