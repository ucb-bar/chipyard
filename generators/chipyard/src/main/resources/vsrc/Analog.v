// See LICENSE for license details

`timescale 1ns/1ps

module AnalogConst #(parameter CONST = 0, parameter WIDTH = 1) (
    output [WIDTH-1:0] io
);

    assign io = CONST;

endmodule
