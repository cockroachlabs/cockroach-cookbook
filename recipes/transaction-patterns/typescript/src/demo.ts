// Run the two-doctor race in each setup and print who got leave. Uses DATABASE_URL.
import { SETUPS, applySchema, connect, twoDoctors } from "./scenarios.ts";

const client = await connect();
await applySchema(client);
await client.end();
for (const setup of Object.keys(SETUPS)) {
  const { abe, betty, onCall } = await twoDoctors(setup);
  console.log(
    `${setup.padEnd(26)} Abe ${abe[0].padEnd(8)} Betty ${betty[0].padEnd(8)} (attempts ${betty[1]})  on call: ${onCall}`,
  );
}
