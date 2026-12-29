# Puts the rules of the network, which hive gives in environment variables, into the first block's file.

# A number that hive writes in base 10 or 16, or nothing
def number:
  if . == null or . == "" then null
  elif startswith("0x") then ltrimstr("0x") | ascii_downcase | explode | reduce .[] as $c (0; . * 16 + if $c > 96 then $c - 87 else $c - 48 end)
  else tonumber
  end;

["shanghai", "cancun", "prague", "osaka", "bpo1", "bpo2", "bpo3", "bpo4", "bpo5", "amsterdam"] as $forks
| .config = ({
    chainId: (env.HIVE_CHAIN_ID | number // 1),
    blobSchedule: (reduce $forks[] as $fork ({};
      ("HIVE_" + ($fork | ascii_upcase) + "_BLOB_") as $name
      | (env[$name + "TARGET"] | number) as $target
      | if $target == null then . else .[$fork] = {
          target: $target,
          max: (env[$name + "MAX"] | number),
          baseFeeUpdateFraction: (env[$name + "BASE_FEE_UPDATE_FRACTION"] | number)
        } end))
  } + (reduce $forks[] as $fork ({};
    (env["HIVE_" + ($fork | ascii_upcase) + "_TIMESTAMP"] | number) as $time
    | if $time == null then . else .[$fork + "Time"] = $time end))
  + (env.HIVE_DEPOSIT_CONTRACT_ADDRESS // "" | if . == "" then {} else { depositContractAddress: . } end))
