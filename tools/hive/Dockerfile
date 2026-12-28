# eth-blood for hive. The program is built outside, and lies beside this file.
FROM ubuntu:24.04
RUN apt-get update && apt-get install -y --no-install-recommends curl jq && rm -rf /var/lib/apt/lists/*
COPY ethblood /usr/local/bin/ethblood
COPY genesis.json genesis.jq start.sh /
COPY enode.sh /hive-bin/enode.sh
RUN chmod +x /start.sh /hive-bin/enode.sh && echo local > /version.txt
EXPOSE 8545 8551 30303 30303/udp
ENTRYPOINT ["/start.sh"]
