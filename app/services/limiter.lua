-- KEYS[1] = the counter key (e.g. "ratelimit:65q127" or "ratelimit:65q127:1.2.3.4")
-- ARGV[1] = window length in seconds
-- ARGV[2] = max allowed requests in that window

local current = redis.call("INCR", KEYS[1])
if current == 1 then
    redis.call("EXPIRE", KEYS[1], ARGV[1])
end
if current > tonumber(ARGV[2]) then
    return 0  -- blocked
else
    return 1  -- allowed
end
