# Validação real por ferramenta — fechamento 1.3.5

29/11/2026. **Cada um dos 60 nomes possui chamada real no escopo indicado:**
40 ferramentas locais, 11 consultas cloud gratuitas, 6 ferramentas de geração/edição
com operações pagas reais e 3 ferramentas de autenticação. **Nenhum mock é
contado nessa matriz.** Isto não significa que todas as opções foram exercitadas.

A consolidação reúne a checagem local/cloud da 1.3.4, seus cinco presets e edição
nativos, e a rodada adicional de autenticação e quatro fluxos 3D. `image_to_3d`
e `text_to_3d` foram enviados pelo executável instalado 1.3.5, após validar as
guardas novas. As provas anteriores dos handlers inalterados não são descritas
como novas execuções da 1.3.5.

## Evidência real e escopo

- Local: 79 chamadas MCP, 40 ferramentas e 16 testes de integração, mais bordado;
  Blender 5.3.0, Cycles CPU/Metal, geometria, rig, render, bake e exportação reais.
- Autenticação: login web, OAuth PKCE e logout em stores temporários reais,
  mesma conta confirmada, credenciais principais inalteradas e temporárias removidas.
  OAuth usou arquivo protegido; não comprova logout pelo backend Keychain ou revogação remota.
- Rodada 3D adicional: quatro fluxos concluídos, downloads GLB, importação e
  inspeção/renderização local. Custos observados: criação 10, CLI geometry 5,
  pipeline texto→3D 15 (10+5) e retexturização 15, total 45 pontos.
- Regressões complementares: 212 testes unitários; 19 deles reexecutados com
  Python `-I` no pacote instalado, sem falhas/skips. CLI real contra HTTP loopback
  e bridges simuladas são evidência do patch, **não sucesso do serviço pago**.
- Instalação: versão/metadados 1.3.5, 22 módulos Python e preload JS iguais à fonte.
  Nenhum novo aplicativo ou dependência foi instalado. Cena original preservada por hash.

Os registros detalhados de conta, tarefas, cotações, prompts, arquivos e hashes
ficam no relatório privado do operador; credenciais e entradas privadas não são
publicadas. A suíte local é reproduzível por
`python tests/integration_stdio_local_tools.py --report-dir ./validation-local`; testes unitários por
`python -W error -m unittest discover -s tests -v` após instalar o pacote.
Autenticação e testes pagos exigem autorização própria, não fazem parte do CI.

### Quatro saídas 3D verificadas

| Fluxo | Triângulos importados | Textura observada | Estado |
| --- | ---: | --- | --- |
| `create_generation` | 496.892 | 1 imagem 4096² | Concluído, GLB importado/renderizado |
| `image_to_3d` | 476.314 | Nenhuma, geometry solicitado | Concluído, GLB importado/renderizado |
| `text_to_3d` | 488.268 | Nenhuma, model_only solicitado | Conceito 2D e GLB concluídos; importado/renderizado |
| `retexture_model` | 50.000 | 2 imagens 8192² | Concluído, GLB importado/renderizado |

Todos são meshes estáticos; essa rodada não solicitou rig. A contagem da malha
e as texturas foram lidas no Blender, não inferidas do nome do arquivo. As vistas
renderizadas amostram aparência e pose, sem comprovar prontidão para impressão.

## Matriz de 60 ferramentas

| Ferramenta | Evidência real | Escopo / limite |
| --- | --- | --- |
| `who_am_i` | chamada real gratuita | Identidade real e prontidão Blender consultadas sem substituição na rodada adicional. |
| `balance` | chamada real gratuita | Consultas antes/depois de cada envio, conciliadas com os custos aprovados; valores da conta permanecem privados. |
| `auth_login_web` | autenticação real | Login web oficial em configuração temporária vazia; mesma conta confirmada; credencial temporária removida. |
| `oauth_status` | chamada real gratuita | Estado de conexão real consultado |
| `oauth_login` | autenticação real | PKCE e troca de código reais em store temporário; identidade confirmada; sessão principal preservada. |
| `oauth_logout` | autenticação real | Store OAuth temporário removido; authenticated=false. Não comprova revogação remota nem backend Keychain. |
| `get_capabilities` | chamada real gratuita | Capacidades reais do serviço recebidas |
| `quote_generation` | chamada real gratuita | Cotação OAuth 3D real de imagem existente; sem create |
| `create_generation` | geração real paga | Cotação OAuth e criação v3 fast com textura, PBR desligado; tarefa concluída, GLB baixado e inspecionado. |
| `quote_image_generation` | chamada real gratuita | Cotações reais OAuth e web_native; sem geração |
| `generate_image` | geração real paga | Cinco presets nativos concluídos e PNGs inspecionados via web_native na 1.3.4; sem novos envios para repetir essa prova. |
| `edit_image` | geração real paga | Edição nativa To Grayscale concluída e baixada na 1.3.4; resultado não é cinza pixel-exato. |
| `list_tasks` | chamada real gratuita | Histórico real consultado |
| `oauth_get_task` | chamada real gratuita | Consulta real de tarefa concluída |
| `get_task_outputs` | chamada real gratuita | Links/outputs reais de tarefa existente |
| `image_to_3d` | geração real paga | CLI da mesma conta, v3 fast geometry sem PBR, com proteção de POST da 1.3.5; resultado baixado e inspecionado. |
| `retexture_model` | geração real paga | GLB e PNG locais → cotação OAuth → submit; tarefa concluída e GLB texturizado inspecionado. Referência remota por ID antes rejeitada não foi corrigida. |
| `query_task` | chamada real gratuita | Consulta real de tarefa 3D existente |
| `download_asset` | chamada real gratuita | PNG existente baixado e verificado sem gerar outro ativo |
| `text_to_3d` | geração real paga | Pipeline instalado 1.3.5: GPT Image 2 nativo → upload → cotação → v3 fast geometry; limites 10/5; modelo baixado e inspecionado. |
| `depth_setup` | operação local real | Status do ambiente neural existente; inferência real em image_to_relief |
| `image_to_relief` | operação local real | Relevo por luminância e neural; STL criado e malha fechada |
| `split_model` | operação local real | Cortes planar pin/dovetail e preview; dois encaixes nas regiões sólidas |
| `multicolor_model` | operação local real | Paleta e 3MF single/by_material; materiais preservados na reimportação |
| `retopology` | operação local real | Voxel e Quad; geometria de saída validada |
| `image_to_embroidery` | operação local real | DST com cabeçalho LA:, tamanho >512 bytes e preview inspecionado |
| `convert_mesh` | operação local real | GLB para STL com reparo e escala 80 mm |
| `send_to_slicer` | operação local real | list_only executado; nenhum fatiador encontrado |
| `blender_status` | operação local real | Blender 5.3.0 detectado no ambiente e workspace temporário |
| `blender_doctor` | operação local real | Cycles Metal real, PNG, GLB e 3MF verificados |
| `blender_load` | operação local real | Reimportação real de 3MF com materiais |
| `blender_inspect` | operação local real | Topologia, limites, materiais, objetos e modificadores conferidos |
| `blender_run_script` | operação local real | Construção de fixtures sintéticas e execução real de bpy/bmesh |
| `blender_render_preview` | operação local real | PNG real CPU; estrutura PNG validada |
| `blender_render_contact_sheet` | operação local real | Quatro vistas reais com overhangs, imagem inspecionada |
| `blender_export` | operação local real | GLB real usado na conversão posterior |
| `blender_export_3mf` | operação local real | 3MF real white_model |
| `blender_render_turntable` | operação local real | Seis frames Cycles Metal e MP4 ffmpeg >1000 bytes; preview inspecionado |
| `blender_maker_preset` | operação local real | Keychain e fridge_magnet com auditoria |
| `blender_session` | operação local real | Save/open de cena sintética, nomes dos objetos preservados |
| `blender_checkpoint` | operação local real | Listagem real; sem criação de backup |
| `blender_scale_to_size` | operação local real | Dimensão resultante 120 mm conferida |
| `blender_center` | operação local real | Assentamento Z=0 e origem verificados |
| `blender_transform` | operação local real | Rotação de objeto quaternion validada |
| `blender_decimate` | operação local real | Faces diminuíram e objeto vizinho preservado |
| `blender_repair` | operação local real | Furo e vértice solto corrigidos; zero boundary edges |
| `blender_split_loose` | operação local real | Duas ilhas recuperadas após união |
| `blender_join` | operação local real | Dois objetos unidos e nomes conferidos |
| `blender_delete_objects` | operação local real | Somente vizinho sintético removido; alvo preservado |
| `blender_apply_modifiers` | operação local real | Modificador aplicado e lista resultante vazia |
| `blender_hollow` | operação local real | Casca e furo de drenagem produzidos |
| `blender_print_audit` | operação local real | Volume positivo, malha fechada e encaixe na impressora |
| `blender_add_base` | operação local real | Base bevel criada e nome verificado |
| `blender_boolean` | operação local real | União real de cubo e esfera |
| `blender_sculpt_smooth` | operação local real | Suavização laplaciana real de Suzanne |
| `blender_lay_flat` | operação local real | Assentamento real antes da exportação |
| `blender_uv_bake` | operação local real | UV e bake DIFFUSE geraram PNG não vazio |
| `blender_lod_chain` | operação local real | Três níveis GLB criados |
| `blender_auto_rig` | operação local real | Humanoide sintético:21 bones,516/516 vértices ponderados,GLB com rig |
| `blender_pose_rig` | operação local real | Pose wave aplicada/baked e armature removida conforme pedido |

## Limites e resultados não comprovados

- `send_to_slicer`: detecção/listagem reais, nenhum slicer instalado. Envio,
  abertura e fatiamento **não exercitados**; não se instalou um app para fechar contagem.
- `blender_checkpoint`: listagem real, sem save/restore/delete para respeitar a
  proibição de backups. `depth_setup`: estado real de ambiente preexistente,
  sem instalação limpa; inferência neural foi exercitada por `image_to_relief`.
- A conexão antiga de um cliente pode manter código/schema anterior. O processo
  stdio instalado novo não prova recarga de uma conexão já aberta. Outro chat
  confirmou nativamente o catálogo da 1.3.4; isso também não reconecta o original.
- Presets nativos funcionam pela rota explícita `web_native`; não foi corrigido
  o erro 1003 no gateway OAuth do provedor. Não há fallback pago automático.
- Resultados remotos foram inspecionados em amostras de vistas. Isso não garante
  qualidade artística perfeita, todas as superfícies, topologia para impressão,
  rig, todas as plataformas ou ausência universal de bugs.
- Proteção CLI é intraprocesso e depende do transporte/caminho revisado. Nunca
  reinicie uma chamada paga ambígua. Os tetos verificam a cotação, cujo cumprimento
  financeiro continua sendo responsabilidade do serviço.

Veja [as proteções da 1.3.5](paid-call-safeguards-1.3.5.md),
[a checagem anterior, com mocks identificados](validation-60-tools-1.3.4.md) e
[a evidência dos presets nativos](native-image-route-1.3.4.md).
