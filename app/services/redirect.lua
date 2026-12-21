-- KEYS[1] = link metadata key       e.g. "link:{code}"
-- KEYS[2] = link rate-limit counter  e.g. "ratelimit:link:{code}"
-- KEYS[3] = IP rate-limit counter    e.g. "ratelimit:link:{code}:ip:{ip}"
-- ARGV[1] = link window (seconds)
-- ARGV[2] = link max requests
-- ARGV[3] = IP window (seconds)
-- ARGV[4] = IP max requests

-- Step 1: look up the link in Redis cache
local link = redis.call("HGETALL", KEYS[1])
if #link == 0 then
    return cjson.encode({status = "not_found"})
end

-- turn the flat list into a table
local data = {}
for i = 1, #link, 2 do
    data[link[i]] = link[i + 1]
end

if data["deleted"] == "1" then
    return cjson.encode({status = "gone"})
end

-- Step 2: rate-limit check (per-link counter)
local link_current = redis.call("INCR", KEYS[2])
if link_current == 1 then
    redis.call("EXPIRE", KEYS[2], ARGV[1])
end

-- Step 3: rate-limit check (per-link-per-IP counter)
local ip_current = redis.call("INCR", KEYS[3])
if ip_current == 1 then
    redis.call("EXPIRE", KEYS[3], ARGV[3])
end

-- Step 4: check limits
if link_current > tonumber(ARGV[2]) or ip_current > tonumber(ARGV[4]) then
    return cjson.encode({status = "rate_limited"})
end

-- Step 5: allowed
return cjson.encode({
    status = "allowed",
    destination_url = data["destination_url"],
    preview = data["preview"] or "0",
    link_id = data["link_id"] or ""
})
