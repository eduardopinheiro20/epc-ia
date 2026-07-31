"""Entrada legada mantida para não quebrar atalhos locais antigos.

A coleta por API foi desativada. Os dados agora entram pela planilha validada
no Spring Boot e na tela "Importar Dados" do Angular.
"""


def main() -> None:
    print(
        "Coletor desativado. Gere a planilha diária no ChatGPT e importe-a "
        "em http://localhost:4200/importar."
    )


if __name__ == "__main__":
    main()
