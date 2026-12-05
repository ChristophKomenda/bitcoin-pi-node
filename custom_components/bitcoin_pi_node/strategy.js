// Native Lovelace strategy. No persistent dashboard writes.
(() => {
    const tag = "ll-strategy-dashboard-bitcoin-pi-node-intelligence";

    class BitcoinIntelligenceStrategy extends HTMLElement {
        static registryDependencies = ["entities", "devices"];
        static noEditor = true;

        static getCreateSuggestions() {
            return {
                title: "Local Node Intelligence",
                icon: "mdi:bitcoin",
            };
        }

        static async generate(config, hass) {
            return await hass.callWS({
                type: "bitcoin_pi_node/dashboard",
            });
        }
    }

    if (!customElements.get(tag)) {
        customElements.define(
            tag,
            BitcoinIntelligenceStrategy
        );
    }

    window.customStrategies ||= [];

    if (!window.customStrategies.some(
        item => item.type === "bitcoin-pi-node-intelligence"
    )) {
        window.customStrategies.push({
            type: "bitcoin-pi-node-intelligence",
            strategyType: "dashboard",
            name: "Local Node Intelligence",
            description:
                "See. Understand. Act. Bitcoin Node Intelligence.",
            documentationURL: "https://github.com/ChristophKomenda/bitcoin-pi-node",
        });
    }
})();
