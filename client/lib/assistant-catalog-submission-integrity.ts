import type {CatalogSubmission,CatalogSubmissionInput} from "./assistant-catalog-contracts";

/** Hash exact stored UTF-8 bytes, independently of JSON object order/escaping. */
export async function verifyCatalogSubmission(saved:CatalogSubmission,boardId:string,requestId:string):Promise<void>{
  if(saved.schema!=="catalog_submission/1"||saved.board_id!==boardId||saved.client_request_id!==requestId||typeof saved.input_json!=="string"||!/^[a-f0-9]{64}$/.test(saved.payload_sha256))throw new Error("The saved submission does not match this catalog request.");
  const bytes=new TextEncoder().encode(saved.input_json);
  if(bytes.byteLength>128*1024)throw new Error("The saved catalog request exceeds its supported byte budget.");
  const hash=Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256",bytes)),value=>value.toString(16).padStart(2,"0")).join("");
  if(hash!==saved.payload_sha256)throw new Error("The saved catalog request failed its input hash check. Refresh it before retrying.");
  const input=JSON.parse(saved.input_json) as CatalogSubmissionInput;
  if(input.kind!==saved.kind||input.body.client_request_id!==requestId)throw new Error("The saved input does not match its catalog request identity.");
  if((saved.status==="recorded")!==Boolean(saved.result)||saved.result&&saved.result.part.project_id!==saved.project_id)throw new Error("The saved submission result does not match its recovery state and project.");
  saved.input=input;
}
